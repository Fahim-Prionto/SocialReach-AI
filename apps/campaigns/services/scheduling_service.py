"""Campaign scheduling, approval, lifecycle, and cancellation service."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from django.db import transaction
from django.utils import timezone

from apps.campaigns.models import Campaign, CampaignEvent, CampaignRecipient, CampaignSettings
from apps.campaigns.services.audience_service import CampaignAudienceService
from apps.campaigns.services.channel_policy_service import ChannelPolicyService
from apps.campaigns.services.state_machine import (
    CampaignRecipientStateMachine,
    InvalidRecipientTransitionError,
)

logger = logging.getLogger(__name__)


class CampaignSchedulingService:
    """Manages campaign lifecycle state transitions, approval workflows, and execution queues."""

    @classmethod
    @transaction.atomic
    def schedule_campaign(
        cls,
        campaign: Campaign,
        scheduled_at: Optional[datetime],
        user,
        timezone_name: str = 'UTC',
    ) -> Campaign:
        """Validates channel policy, quotas, limits, and schedules a campaign under row lock."""
        campaign = Campaign.objects.select_for_update(of=('self',)).select_related('business', 'channel_connection').get(pk=campaign.pk)

        if not campaign.is_editable:
            raise ValueError(f"Campaign in {campaign.status} state cannot be scheduled.")

        # Validate tenant channel policy & active connection
        policy_res = ChannelPolicyService.validate_campaign_channel(campaign)
        if not policy_res.eligible:
            raise ValueError(policy_res.reason)

        # Ensure audience recipients are compiled
        if campaign.eligible_recipients <= 0:
            eligible, _ = CampaignAudienceService.compile_campaign_recipients(campaign)
            if eligible <= 0:
                raise ValueError("Campaign audience has 0 eligible recipients.")

        # Lock settings row to prevent concurrent quota / active-campaign limit bypass
        camp_settings, _ = CampaignSettings.objects.select_for_update().get_or_create(business=campaign.business)
        if campaign.eligible_recipients > camp_settings.max_audience_size:
            raise ValueError(
                f"Audience size ({campaign.eligible_recipients}) exceeds maximum allowed audience size ({camp_settings.max_audience_size})."
            )

        if campaign.eligible_recipients > camp_settings.remaining_quota:
            raise ValueError(
                f"Audience size ({campaign.eligible_recipients}) exceeds remaining monthly quota ({camp_settings.remaining_quota})."
            )

        active_campaigns_count = Campaign.objects.filter(
            business=campaign.business,
            status__in=[Campaign.Status.SCHEDULED, Campaign.Status.SENDING, Campaign.Status.PAUSED],
        ).exclude(pk=campaign.pk).count()
        if active_campaigns_count >= camp_settings.max_active_campaigns:
            raise ValueError(
                f"Maximum active campaigns limit ({camp_settings.max_active_campaigns}) reached."
            )

        now = timezone.now()
        target_time = scheduled_at or now
        if timezone.is_naive(target_time):
            target_time = timezone.make_aware(target_time, timezone.get_current_timezone())

        campaign.scheduled_at = target_time
        campaign.timezone = timezone_name

        # Check if approval is required
        from apps.businesses.models import BusinessMembership
        membership = BusinessMembership.objects.filter(business=campaign.business, user=user).first()
        is_owner = getattr(campaign.business, 'owner_id', None) == getattr(user, 'id', None)
        is_admin = (
            getattr(user, 'is_superuser', False)
            or is_owner
            or (membership and membership.role in ('BUSINESS_ADMIN', 'OWNER'))
        )

        if camp_settings.require_approval and not is_admin:
            campaign.status = Campaign.Status.PENDING_APPROVAL
            campaign.save(update_fields=['status', 'scheduled_at', 'timezone', 'updated_at'])
            CampaignEvent.objects.create(
                business=campaign.business,
                campaign=campaign,
                actor=user if getattr(user, 'is_authenticated', False) else None,
                event_type=CampaignEvent.EventType.SUBMITTED_FOR_APPROVAL,
                details={'scheduled_at': str(target_time), 'submitted_by': getattr(user, 'email', '')},
            )
            return campaign

        campaign.status = Campaign.Status.SCHEDULED
        campaign.save(update_fields=['status', 'scheduled_at', 'timezone', 'updated_at'])

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.SCHEDULED,
            details={'scheduled_at': str(target_time), 'scheduled_by': getattr(user, 'email', '')},
        )

        # Kick off execution after transaction commits if due immediately
        if target_time <= now:
            cid = campaign.id
            transaction.on_commit(lambda: cls._dispatch_campaign_task(cid))

        return campaign

    @classmethod
    @transaction.atomic
    def approve_campaign(cls, campaign: Campaign, user) -> Campaign:
        """Approves a pending campaign and transitions it to SCHEDULED after quota re-check."""
        campaign = Campaign.objects.select_for_update(of=('self',)).select_related('business', 'channel_connection').get(pk=campaign.pk)
        if campaign.status != Campaign.Status.PENDING_APPROVAL:
            raise ValueError(f"Campaign #{campaign.id} is not pending approval.")

        policy_res = ChannelPolicyService.validate_campaign_channel(campaign)
        if not policy_res.eligible:
            raise ValueError(policy_res.reason)

        camp_settings, _ = CampaignSettings.objects.select_for_update().get_or_create(business=campaign.business)
        if campaign.eligible_recipients > camp_settings.remaining_quota:
            raise ValueError(
                f"Audience size ({campaign.eligible_recipients}) exceeds remaining monthly quota ({camp_settings.remaining_quota})."
            )

        now = timezone.now()
        campaign.status = Campaign.Status.SCHEDULED
        campaign.approved_by = user
        campaign.approved_at = now
        campaign.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at'])

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.APPROVED,
            details={'approved_by': getattr(user, 'email', '')},
        )

        if not campaign.scheduled_at or campaign.scheduled_at <= now:
            cid = campaign.id
            transaction.on_commit(lambda: cls._dispatch_campaign_task(cid))

        return campaign

    @classmethod
    @transaction.atomic
    def reject_campaign(cls, campaign: Campaign, user, reason: str = '') -> Campaign:
        """Rejects a pending campaign and returns it to DRAFT."""
        campaign = Campaign.objects.select_for_update().get(pk=campaign.pk)
        if campaign.status != Campaign.Status.PENDING_APPROVAL:
            raise ValueError(f"Campaign #{campaign.id} is not pending approval.")

        campaign.status = Campaign.Status.DRAFT
        campaign.rejection_reason = reason
        campaign.save(update_fields=['status', 'rejection_reason', 'updated_at'])

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.REJECTED,
            details={'rejected_by': getattr(user, 'email', ''), 'reason': reason},
        )
        return campaign

    @classmethod
    @transaction.atomic
    def cancel_campaign(cls, campaign: Campaign, user, reason: str = '') -> Campaign:
        """
        Safely cancels an active or scheduled campaign:
        - Marks campaign CANCELLED with actor, timestamp, and reason.
        - Cancels only PENDING recipients (pre-dispatch).
        - Preserves PROCESSING (in-flight), SENT, DELIVERED, READ, FAILED, SKIPPED, and UNKNOWN recipients.
        """
        campaign = Campaign.objects.select_for_update().get(pk=campaign.pk)
        if not campaign.can_cancel:
            raise ValueError(f"Campaign #{campaign.id} in {campaign.status} state cannot be cancelled.")

        now = timezone.now()
        campaign.status = Campaign.Status.CANCELLED
        campaign.cancelled_by = user if getattr(user, 'is_authenticated', False) else None
        campaign.cancelled_at = now
        campaign.cancellation_reason = reason
        campaign.save(update_fields=['status', 'cancelled_by', 'cancelled_at', 'cancellation_reason', 'updated_at'])

        # Cancel only PENDING (pre-dispatch) recipients; do NOT falsely overwrite in-flight or accepted sends
        pending_ids = list(
            campaign.recipients.filter(status=CampaignRecipient.Status.PENDING).values_list('id', flat=True)
        )
        cancelled_count = 0
        for rid in pending_ids:
            try:
                CampaignRecipientStateMachine.transition(
                    rid,
                    CampaignRecipient.Status.CANCELLED,
                    business=campaign.business,
                    actor=user if getattr(user, 'is_authenticated', False) else None,
                    update_fields_extra={'exclusion_reason': CampaignRecipient.ExclusionReason.CAMPAIGN_CANCELLED},
                    allow_same_noop=True,
                )
                cancelled_count += 1
            except InvalidRecipientTransitionError:
                continue

        in_flight_count = campaign.recipients.filter(status=CampaignRecipient.Status.PROCESSING).count()

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.CANCELLED,
            details={
                'cancelled_by': getattr(user, 'email', ''),
                'reason': reason,
                'cancelled_pending': cancelled_count,
                'preserved_in_flight': in_flight_count,
            },
        )
        return campaign

    @classmethod
    @transaction.atomic
    def pause_campaign(cls, campaign: Campaign, user) -> Campaign:
        """Pauses a sending campaign safely under row lock."""
        campaign = Campaign.objects.select_for_update().get(pk=campaign.pk)
        if not campaign.can_pause:
            raise ValueError(f"Campaign #{campaign.id} in {campaign.status} state cannot be paused.")

        campaign.status = Campaign.Status.PAUSED
        campaign.paused_at = timezone.now()
        campaign.save(update_fields=['status', 'paused_at', 'updated_at'])

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.PAUSED,
            details={'paused_by': getattr(user, 'email', '')},
        )
        return campaign

    @classmethod
    @transaction.atomic
    def resume_campaign(cls, campaign: Campaign, user) -> Campaign:
        """Resumes a paused campaign after re-validating channel policy."""
        campaign = Campaign.objects.select_for_update(of=('self',)).select_related('business', 'channel_connection').get(pk=campaign.pk)
        if not campaign.can_resume:
            raise ValueError(f"Campaign #{campaign.id} in {campaign.status} state cannot be resumed.")

        policy_res = ChannelPolicyService.validate_campaign_channel(campaign)
        if not policy_res.eligible:
            raise ValueError(policy_res.reason)

        campaign.status = Campaign.Status.SENDING
        campaign.save(update_fields=['status', 'updated_at'])

        CampaignEvent.objects.create(
            business=campaign.business,
            campaign=campaign,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            event_type=CampaignEvent.EventType.RESUMED,
            details={'resumed_by': getattr(user, 'email', '')},
        )

        cid = campaign.id
        transaction.on_commit(lambda: cls._dispatch_campaign_task(cid))
        return campaign

    @classmethod
    def _dispatch_campaign_task(cls, campaign_id: int) -> None:
        """Enqueues Celery background task for campaign dispatch."""
        try:
            from apps.campaigns.tasks import execute_scheduled_campaign
            from django.conf import settings
            always_eager = getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False)
            if always_eager:
                execute_scheduled_campaign(campaign_id)
            else:
                try:
                    execute_scheduled_campaign.delay(campaign_id)
                except Exception:
                    execute_scheduled_campaign(campaign_id)
        except Exception as exc:
            logger.warning("Failed to dispatch campaign task for #%d: %s", campaign_id, exc)
