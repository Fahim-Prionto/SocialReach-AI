"""Consent, opt-out keyword processing, and marketing suppression service."""
from __future__ import annotations

import logging
import re
from typing import Optional

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.campaigns.models import (
    Campaign,
    CampaignEvent,
    CampaignRecipient,
    CampaignSettings,
    CampaignSuppressionAuditLog,
    CampaignSuppressionRecord,
)
from apps.campaigns.services.state_machine import (
    CampaignRecipientStateMachine,
    InvalidRecipientTransitionError,
)
from apps.crm.models import CRMActivity

logger = logging.getLogger(__name__)

DEFAULT_OPT_OUT_KEYWORDS = ['STOP', 'UNSUBSCRIBE', 'OPT OUT', 'OPTOUT', 'CANCEL', 'QUIT', 'OFF']


class CampaignComplianceService:
    """Safeguards recipient consent, manages opt-outs, and handles suppression lists."""

    @staticmethod
    def normalize_destination(destination: str, channel_type: str = 'ALL') -> str:
        raw = (destination or '').strip()
        if not raw:
            return ''
        if channel_type == 'WHATSAPP' or (channel_type == 'ALL' and raw.startswith('+')):
            cleaned = re.sub(r'[^\d+]', '', raw)
            if cleaned and not cleaned.startswith('+') and cleaned.isdigit():
                cleaned = f'+{cleaned}'
            return cleaned
        return raw

    @classmethod
    def check_and_process_opt_out(
        cls,
        business,
        text_content: str,
        destination: str,
        channel_type: str = 'ALL',
        customer=None,
        contact=None,
    ) -> bool:
        """
        Inspects message content against configured opt-out keywords.
        Normalizes punctuation and guards against mid-sentence false positives.
        If matched, suppresses the recipient and removes them from pending queues.
        Returns True if opt-out was detected and processed.
        """
        if not text_content or not destination:
            return False

        camp_settings, _ = CampaignSettings.objects.get_or_create(business=business)
        keywords = [
            k.upper().strip()
            for k in (camp_settings.opt_out_keywords or DEFAULT_OPT_OUT_KEYWORDS)
            if k and k.strip()
        ]

        # Strip outer whitespace and trailing/leading punctuation (e.g., "STOP!", "Stop.")
        cleaned_text = re.sub(r'^[\s.!?,;:"\']+|[\s.!?,;:"\']+$', '', text_content.upper())
        if not cleaned_text:
            return False

        # Avoid false positives on long questions/conversational sentences
        if len(cleaned_text) > 60 and '?' in text_content:
            return False

        matched = False
        for kw in keywords:
            escaped = re.escape(kw)
            if cleaned_text == kw:
                matched = True
                break
            if len(cleaned_text) <= 40 and (
                re.match(rf'^{escaped}\b', cleaned_text)
                or re.search(rf'\b{escaped}$', cleaned_text)
            ):
                matched = True
                break

        if not matched:
            return False

        normalized_dest = cls.normalize_destination(destination, channel_type)
        cls.suppress_recipient(
            business=business,
            destination=normalized_dest,
            channel_type=channel_type,
            reason=CampaignSuppressionRecord.Reason.OPT_OUT,
            opt_out_text=text_content[:255],
            customer=customer,
            contact=contact,
        )
        return True

    @classmethod
    @transaction.atomic
    def suppress_recipient(
        cls,
        business,
        destination: str,
        channel_type: str = 'ALL',
        reason: str = CampaignSuppressionRecord.Reason.OPT_OUT,
        opt_out_text: str = '',
        customer=None,
        contact=None,
        actor=None,
    ) -> CampaignSuppressionRecord:
        """Registers a destination on the marketing suppression list and cancels pending sends."""
        normalized_dest = cls.normalize_destination(destination, channel_type)
        now = timezone.now()

        existing = CampaignSuppressionRecord.objects.select_for_update().filter(
            business=business,
            destination=normalized_dest,
            channel_type=channel_type,
        ).first()

        if existing:
            action = (
                CampaignSuppressionAuditLog.Action.REACTIVATED
                if not existing.is_active
                else CampaignSuppressionAuditLog.Action.SUPPRESSED
            )
            existing.reason = reason
            existing.opt_out_text = opt_out_text
            existing.is_active = True
            if customer is not None:
                existing.customer = customer
            if contact is not None:
                existing.contact = contact
            if actor is not None:
                existing.added_by = actor
            existing.suppressed_at = now
            existing.save()
            record = existing
        else:
            action = CampaignSuppressionAuditLog.Action.SUPPRESSED
            record = CampaignSuppressionRecord.objects.create(
                business=business,
                destination=normalized_dest,
                channel_type=channel_type,
                reason=reason,
                opt_out_text=opt_out_text,
                is_active=True,
                customer=customer,
                contact=contact,
                added_by=actor,
                suppressed_at=now,
            )

        CampaignSuppressionAuditLog.objects.create(
            business=business,
            suppression_record=record,
            action=action,
            actor=actor,
            reason=opt_out_text or reason,
            details={'channel_type': channel_type, 'destination': normalized_dest},
        )

        # Mark Contact with OPT_OUT status if linked so automation/inbox also honors it
        if contact is not None:
            try:
                contact_tags = [t.strip() for t in (contact.tags or '').split(',') if t.strip()]
                if 'OPT_OUT' not in [t.upper() for t in contact_tags]:
                    contact_tags.append('OPT_OUT')
                    contact.tags = ', '.join(contact_tags)
                contact.status = 'OPT_OUT'
                contact.save(update_fields=['status', 'tags', 'updated_at'])
            except Exception as exc:
                logger.warning("Could not tag contact #%s as OPT_OUT: %s", getattr(contact, 'id', None), exc)

        # Cancel any PENDING campaign recipients matching destination + channel scope
        dest_candidates = {normalized_dest, (destination or '').strip()}
        pending_qs = CampaignRecipient.objects.select_for_update().filter(
            business=business,
            destination__in=dest_candidates,
            status=CampaignRecipient.Status.PENDING,
        )
        if channel_type and channel_type != 'ALL':
            pending_qs = pending_qs.filter(channel_type=channel_type)

        for r in pending_qs:
            try:
                CampaignRecipientStateMachine.transition(
                    r.id,
                    CampaignRecipient.Status.SKIPPED,
                    business=business,
                    actor=actor,
                    event_type=CampaignEvent.EventType.OPT_OUT,
                    event_details={'destination': normalized_dest, 'text': opt_out_text},
                    update_fields_extra={'exclusion_reason': CampaignRecipient.ExclusionReason.OPTED_OUT},
                    allow_same_noop=True,
                )
                Campaign.objects.filter(id=r.campaign_id).update(opted_out_count=F('opted_out_count') + 1)
            except InvalidRecipientTransitionError:
                continue

        # Log in CRM if customer is linked
        if customer:
            CRMActivity.objects.create(
                business=business,
                customer=customer,
                activity_type=CRMActivity.ActivityType.NOTE,
                subject="Customer Opted Out of Campaigns",
                description=f"Recipient opted out ({channel_type}): '{opt_out_text}'. Added to suppression list.",
                performed_by=actor,
                activity_date=now,
            )

        logger.info("Suppressed recipient %s (%s) for business #%d (reason=%s)", normalized_dest, channel_type, business.id, reason)
        return record

    @classmethod
    @transaction.atomic
    def revoke_suppression(
        cls,
        record: CampaignSuppressionRecord,
        actor,
        reason: str = '',
    ) -> CampaignSuppressionRecord:
        """
        Safely deactivates a suppression record instead of deleting historical consent proof.
        Requires an authorized actor and records an immutable CampaignSuppressionAuditLog.
        """
        if not actor or not getattr(actor, 'is_authenticated', False):
            raise ValueError("Authorized actor is required to revoke a suppression record.")
        clean_reason = (reason or '').strip()
        if not clean_reason:
            raise ValueError("A documented revocation reason is required to revoke suppression.")

        locked = CampaignSuppressionRecord.objects.select_for_update().get(pk=record.pk, business=record.business)
        now = timezone.now()
        locked.is_active = False
        locked.revoked_by = actor
        locked.revoked_at = now
        locked.revocation_reason = clean_reason
        locked.save(update_fields=['is_active', 'revoked_by', 'revoked_at', 'revocation_reason', 'updated_at'])

        CampaignSuppressionAuditLog.objects.create(
            business=locked.business,
            suppression_record=locked,
            action=CampaignSuppressionAuditLog.Action.REVOKED,
            actor=actor,
            reason=clean_reason,
            details={'channel_type': locked.channel_type, 'destination': locked.destination},
        )
        return locked

    @classmethod
    def is_suppressed(cls, business, destination: str, channel_type: str = 'ALL') -> bool:
        """Returns True if the destination is actively suppressed for the business and channel."""
        raw_dest = (destination or '').strip()
        if not raw_dest:
            return False
        normalized_dest = cls.normalize_destination(raw_dest, channel_type)
        candidates = {raw_dest, normalized_dest}
        if raw_dest.startswith('+'):
            candidates.add(raw_dest.lstrip('+'))
        elif raw_dest.isdigit():
            candidates.add(f'+{raw_dest}')

        qs = CampaignSuppressionRecord.objects.filter(
            business=business,
            destination__in=candidates,
            is_active=True,
        )
        if channel_type and channel_type != 'ALL':
            qs = qs.filter(channel_type__in=[channel_type, 'ALL'])
        return qs.exists()
