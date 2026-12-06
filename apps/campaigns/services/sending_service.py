"""
Campaign queue processor, lease-protected dispatcher, outcome classifier,
rate-limit enforcer, and Meta provider integration service.
"""
from __future__ import annotations

import inspect
import logging
import socket
import uuid
from datetime import timedelta
from typing import Optional
from zoneinfo import ZoneInfo

import requests
from django.db import models as dj_models
from django.db import transaction
from django.utils import timezone

from apps.campaigns.models import (
    Campaign,
    CampaignDispatchAttempt,
    CampaignEvent,
    CampaignRecipient,
    CampaignSettings,
)
from apps.campaigns.services.channel_policy_service import ChannelPolicyService
from apps.campaigns.services.rate_limit_service import CampaignRateLimitService
from apps.campaigns.services.state_machine import (
    CampaignRecipientStateMachine,
    InvalidRecipientTransitionError,
)
from apps.contacts.models import Contact
from apps.integrations.services.meta_base_client import MetaAPIError, MetaAmbiguousTimeoutError
from apps.unified_inbox.models import Conversation
from apps.whatsapp.services.client import WhatsAppAPIError, WhatsAppAmbiguousTimeoutError

logger = logging.getLogger(__name__)

WORKER_ID = socket.gethostname()
LEASE_MINUTES = 5
RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}


def _call_with_optional_timeout_flag(func, **kwargs):
    """Calls *func* passing retry_on_timeout=False only if accepted by its signature."""
    target = getattr(func, 'side_effect', None)
    check_fn = target if callable(target) else func
    try:
        sig = inspect.signature(check_fn)
        if 'retry_on_timeout' in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            kwargs['retry_on_timeout'] = False
    except (TypeError, ValueError):
        pass
    return func(**kwargs)


class CampaignSendingService:
    """Dispatches campaign messages across WhatsApp, Messenger, and Instagram safely."""

    BATCH_SIZE = 50

    @classmethod
    def _is_within_sending_window(cls, campaign: Campaign) -> bool:
        """Checks campaign sending_window_start / sending_window_end if configured."""
        if not campaign.sending_window_start or not campaign.sending_window_end:
            return True
        try:
            tz = ZoneInfo(campaign.timezone or 'UTC')
        except Exception:
            tz = ZoneInfo('UTC')
        local_time = timezone.now().astimezone(tz).time()
        start = campaign.sending_window_start
        end = campaign.sending_window_end
        if start <= end:
            return start <= local_time <= end
        # Overnight window (e.g., 22:00 -> 06:00)
        return local_time >= start or local_time <= end

    @classmethod
    def execute_campaign(cls, campaign_id: int, expected_business_id: Optional[int] = None) -> dict:
        """
        Executes campaign recipient queue in concurrency-safe batches.
        Uses row locking + processing leases to prevent duplicate worker execution,
        while never holding DB locks across external HTTP requests.
        """
        with transaction.atomic():
            qs = Campaign.objects.select_for_update(of=('self',)).select_related('business', 'channel_connection')
            if expected_business_id is not None:
                qs = qs.filter(business_id=expected_business_id)
            campaign = qs.filter(id=campaign_id).first()
            if not campaign:
                return {'status': 'not_found'}

            if campaign.status not in (Campaign.Status.SCHEDULED, Campaign.Status.SENDING):
                logger.info("Campaign #%d is in %s status; skipping execution.", campaign_id, campaign.status)
                return {'status': 'skipped', 'current_status': campaign.status}

            # Verify business & channel connection before starting
            chan_check = ChannelPolicyService.validate_campaign_channel(campaign)
            if not chan_check.eligible:
                logger.warning("Campaign #%d failed pre-execution channel check: %s", campaign_id, chan_check.reason)
                return {'status': 'blocked', 'reason': chan_check.reason, 'code': chan_check.code}

            if not cls._is_within_sending_window(campaign):
                logger.info("Campaign #%d outside sending window; deferring execution.", campaign_id)
                return {'status': 'deferred_window'}

            if campaign.status == Campaign.Status.SCHEDULED:
                campaign.status = Campaign.Status.SENDING
                campaign.started_at = campaign.started_at or timezone.now()
                campaign.save(update_fields=['status', 'started_at', 'updated_at'])

                CampaignEvent.objects.create(
                    business=campaign.business,
                    campaign=campaign,
                    event_type=CampaignEvent.EventType.STARTED,
                    details={'started_at': str(campaign.started_at), 'worker': WORKER_ID},
                )

        CampaignSettings.objects.get_or_create(business=campaign.business)

        processed_this_run = 0
        sent_this_run = 0
        failed_this_run = 0
        skipped_this_run = 0
        unknown_this_run = 0
        rate_limited = False

        while True:
            campaign.refresh_from_db()
            if campaign.status in (Campaign.Status.PAUSED, Campaign.Status.CANCELLED):
                logger.info("Campaign #%d was %s during execution. Halting.", campaign.id, campaign.status)
                break

            if not cls._is_within_sending_window(campaign):
                logger.info("Campaign #%d reached end of sending window. Halting.", campaign.id)
                break

            now = timezone.now()
            lease_expiry = now + timedelta(minutes=LEASE_MINUTES)

            # Claim a batch of eligible PENDING recipients using skip_locked + leases
            claimed_pairs: list[tuple[int, str]] = []
            with transaction.atomic():
                batch_ids = list(
                    CampaignRecipient.objects.select_for_update(skip_locked=True)
                    .filter(
                        campaign_id=campaign.id,
                        business_id=campaign.business_id,
                        status=CampaignRecipient.Status.PENDING,
                    )
                    .filter(
                        dj_models.Q(next_retry_at__isnull=True) | dj_models.Q(next_retry_at__lte=now)
                    )
                    .values_list('id', flat=True)[:cls.BATCH_SIZE]
                )

                if not batch_ids:
                    break

                for rid in batch_ids:
                    token = uuid.uuid4().hex
                    try:
                        rec = CampaignRecipientStateMachine.transition(
                            rid,
                            CampaignRecipient.Status.PROCESSING,
                            business=campaign.business,
                            update_fields_extra={
                                'locked_at': now,
                                'locked_by': WORKER_ID,
                                'lease_expires_at': lease_expiry,
                                'processing_token': token,
                            },
                        )
                        if rec:
                            claimed_pairs.append((rec.id, token))
                    except InvalidRecipientTransitionError:
                        continue

            if not claimed_pairs:
                break

            # Dispatch each recipient individually outside the batch lock
            for rid, token in claimed_pairs:
                outcome_tag = cls._dispatch_claimed_recipient(campaign.id, campaign.business_id, rid, token)
                if outcome_tag == 'HALT_PAUSED':
                    break
                if outcome_tag == 'HALT_CANCELLED':
                    break
                if outcome_tag == 'RATE_LIMITED':
                    rate_limited = True
                    break

                processed_this_run += 1
                if outcome_tag == 'SENT':
                    sent_this_run += 1
                elif outcome_tag == 'FAILED':
                    failed_this_run += 1
                elif outcome_tag == 'SKIPPED':
                    skipped_this_run += 1
                elif outcome_tag == 'UNKNOWN':
                    unknown_this_run += 1

            campaign.refresh_from_db()
            if campaign.status in (Campaign.Status.PAUSED, Campaign.Status.CANCELLED) or rate_limited:
                break

        # Evaluate completion status
        remaining_pending_or_active = CampaignRecipient.objects.filter(
            campaign=campaign,
            status__in=[CampaignRecipient.Status.PENDING, CampaignRecipient.Status.PROCESSING],
        ).count()

        if remaining_pending_or_active == 0:
            with transaction.atomic():
                campaign = Campaign.objects.select_for_update().get(pk=campaign.id)
                if campaign.status == Campaign.Status.SENDING:
                    campaign.status = Campaign.Status.COMPLETED
                    campaign.completed_at = timezone.now()
                    campaign.save(update_fields=['status', 'completed_at', 'updated_at'])

                    CampaignEvent.objects.create(
                        business=campaign.business,
                        campaign=campaign,
                        event_type=CampaignEvent.EventType.COMPLETED,
                        details={
                            'sent': campaign.sent_count,
                            'delivered': campaign.delivered_count,
                            'failed': campaign.failed_count,
                            'skipped': campaign.skipped_count,
                        },
                    )
                    cid = campaign.id
                    transaction.on_commit(lambda: cls._dispatch_campaign_automation_event_by_id(cid, 'CAMPAIGN_COMPLETED'))

        return {
            'status': 'finished' if remaining_pending_or_active == 0 else 'partial',
            'processed': processed_this_run,
            'sent': sent_this_run,
            'failed': failed_this_run,
            'skipped': skipped_this_run,
            'unknown': unknown_this_run,
            'rate_limited': rate_limited,
            'remaining': remaining_pending_or_active,
        }

    @classmethod
    def _dispatch_claimed_recipient(
        cls,
        campaign_id: int,
        business_id: int,
        recipient_id: int,
        processing_token: str,
    ) -> str:
        """
        Safely validates, dispatches, and records outcomes for a leased recipient.
        DB row locks are NEVER held across external HTTP calls.
        """
        from apps.campaigns.services.audience_service import CampaignAudienceService

        now = timezone.now()

        # ── Step 1: Pre-dispatch transactional revalidation (NO HTTP here) ─────
        with transaction.atomic():
            campaign = Campaign.objects.select_related('business', 'channel_connection', 'template').get(
                pk=campaign_id, business_id=business_id
            )
            recipient = CampaignRecipient.objects.select_for_update(of=('self',)).select_related(
                'customer', 'lead', 'contact'
            ).filter(pk=recipient_id, campaign_id=campaign_id, business_id=business_id).first()

            if not recipient or recipient.status != CampaignRecipient.Status.PROCESSING:
                return 'IGNORED'
            if recipient.processing_token != processing_token:
                return 'IGNORED'

            # Pause / Cancellation check right before dispatch
            if campaign.status == Campaign.Status.PAUSED:
                CampaignRecipientStateMachine.transition(
                    recipient.id,
                    CampaignRecipient.Status.PENDING,
                    business=campaign.business,
                    allow_same_noop=True,
                )
                return 'HALT_PAUSED'

            if campaign.status == Campaign.Status.CANCELLED:
                CampaignRecipientStateMachine.transition(
                    recipient.id,
                    CampaignRecipient.Status.CANCELLED,
                    business=campaign.business,
                    update_fields_extra={'exclusion_reason': CampaignRecipient.ExclusionReason.CAMPAIGN_CANCELLED},
                    allow_same_noop=True,
                )
                return 'HALT_CANCELLED'

            # Resolve conversation safely
            conversation = cls._resolve_or_create_conversation(campaign, recipient)

            # Revalidate consent, suppression, business, channel connection, Meta policy & quota
            policy_res = ChannelPolicyService.validate_dispatch(
                campaign=campaign,
                recipient=recipient,
                conversation=conversation,
                check_quota=True,
            )

            if not policy_res.eligible:
                if policy_res.code in ('SUPPRESSED', 'WINDOW_EXPIRED', 'REQUIRES_APPROVED_TEMPLATE', 'QUOTA_REACHED', 'INELIGIBLE', 'RECIPIENT_UNAVAILABLE', 'CHANNEL_UNSUPPORTED', 'CUSTOMER_INACTIVE'):
                    event_type = (
                        CampaignEvent.EventType.OPT_OUT
                        if policy_res.exclusion_reason == CampaignRecipient.ExclusionReason.OPTED_OUT
                        else CampaignEvent.EventType.POLICY_BLOCKED
                    )
                    CampaignRecipientStateMachine.transition(
                        recipient.id,
                        CampaignRecipient.Status.SKIPPED,
                        business=campaign.business,
                        event_type=event_type,
                        event_details={'code': policy_res.code, 'reason': policy_res.reason},
                        update_fields_extra={
                            'exclusion_reason': policy_res.exclusion_reason,
                            'dispatch_outcome': CampaignRecipient.DispatchOutcome.REJECTED,
                            'error_code': policy_res.code,
                            'error_message': policy_res.reason[:500],
                        },
                    )
                    return 'SKIPPED'

                # Connection inactive / business inactive -> fail without retry
                CampaignRecipientStateMachine.transition(
                    recipient.id,
                    CampaignRecipient.Status.FAILED,
                    business=campaign.business,
                    event_type=CampaignEvent.EventType.FAILED,
                    event_details={'code': policy_res.code, 'reason': policy_res.reason},
                    update_fields_extra={
                        'exclusion_reason': policy_res.exclusion_reason,
                        'dispatch_outcome': CampaignRecipient.DispatchOutcome.TERMINAL_FAILURE,
                        'error_code': policy_res.code,
                        'error_message': policy_res.reason[:500],
                    },
                )
                return 'FAILED'

            # Enforce cross-worker rate limit
            allowed_slot, rl_reason = CampaignRateLimitService.acquire_slot(
                campaign.business, campaign.channel_connection
            )
            if not allowed_slot:
                logger.info("Rate limit reached for business #%d: %s", campaign.business_id, rl_reason)
                CampaignRecipientStateMachine.transition(
                    recipient.id,
                    CampaignRecipient.Status.PENDING,
                    business=campaign.business,
                    update_fields_extra={'next_retry_at': now + timedelta(seconds=60)},
                )
                return 'RATE_LIMITED'

            # Compute rendered text
            content = recipient.rendered_content
            if not content:
                target = {'customer': recipient.customer, 'lead': recipient.lead, 'contact': recipient.contact}
                content = CampaignAudienceService.render_personalized_content(
                    campaign.message_body, target, campaign.business
                )

            # Record immutable attempt BEFORE calling provider
            attempt_number = recipient.attempt_count + 1
            attempt_identifier = f"att:{recipient.id}:{attempt_number}:{processing_token[:8]}"
            attempt = CampaignDispatchAttempt.objects.create(
                business=campaign.business,
                campaign=campaign,
                recipient=recipient,
                channel_type=campaign.channel_type,
                attempt_number=attempt_number,
                attempt_identifier=attempt_identifier,
                request_timestamp=now,
                outcome=CampaignRecipient.DispatchOutcome.NONE,
                retry_decision=CampaignDispatchAttempt.RetryDecision.COMPLETED,
                request_context={
                    'send_mode': policy_res.send_mode,
                    'channel_connection_id': campaign.channel_connection_id,
                    'template_name': campaign.whatsapp_template_name or '',
                },
            )

        # ── Step 2: Execute external Meta API call OUTSIDE transaction ────────
        msg = None
        caught_exc: Optional[Exception] = None
        try:
            if not conversation:
                raise ValueError("Could not establish a Unified Inbox conversation for recipient.")

            if campaign.channel_type == 'WHATSAPP':
                from apps.whatsapp.services.message_service import WhatsAppMessageService
                if policy_res.send_mode == 'WHATSAPP_TEMPLATE':
                    tmpl_name = (campaign.whatsapp_template_name or '').strip()
                    if not tmpl_name and campaign.template and campaign.template.is_whatsapp_official:
                        tmpl_name = (campaign.template.whatsapp_template_name or '').strip()
                    tmpl_lang = (
                        campaign.whatsapp_template_language
                        or (campaign.template.whatsapp_language if campaign.template else '')
                        or 'en'
                    )
                    components = cls._build_whatsapp_template_components(campaign, content)
                    msg = _call_with_optional_timeout_flag(
                        WhatsAppMessageService.send_template_message,
                        conversation=conversation,
                        template_name=tmpl_name,
                        language_code=tmpl_lang,
                        components=components,
                        sender_user=campaign.created_by,
                        rendered_text=content,
                    )
                else:
                    msg = _call_with_optional_timeout_flag(
                        WhatsAppMessageService.send_text_message,
                        conversation=conversation,
                        text=content,
                        sender_user=campaign.created_by,
                    )
            elif campaign.channel_type == 'FACEBOOK':
                from apps.integrations.services.messenger_service import MessengerService
                msg = _call_with_optional_timeout_flag(
                    MessengerService.send_text_message,
                    conversation=conversation,
                    text=content,
                    sender_user=campaign.created_by,
                )
            elif campaign.channel_type == 'INSTAGRAM':
                from apps.integrations.services.instagram_service import InstagramService
                msg = _call_with_optional_timeout_flag(
                    InstagramService.send_text_message,
                    conversation=conversation,
                    text=content,
                    sender_user=campaign.created_by,
                )
            else:
                raise ValueError(f"Unsupported channel type: {campaign.channel_type}")
        except Exception as exc:
            caught_exc = exc

        # ── Step 3: Post-dispatch transactional outcome persistence ────────────
        done_at = timezone.now()
        if caught_exc is None:
            if msg:
                if isinstance(msg.raw_payload, dict):
                    msg.raw_payload['campaign_id'] = campaign.id
                    msg.raw_payload['campaign_recipient_id'] = recipient.id
                    msg.save(update_fields=['raw_payload'])

            ext_id = getattr(msg, 'external_message_id', '') or ''
            with transaction.atomic():
                CampaignDispatchAttempt.objects.filter(pk=attempt.id).update(
                    completion_timestamp=done_at,
                    outcome=CampaignRecipient.DispatchOutcome.ACCEPTED,
                    provider_message_id=ext_id,
                    retry_decision=CampaignDispatchAttempt.RetryDecision.COMPLETED,
                )
                CampaignRecipientStateMachine.transition(
                    recipient_id,
                    CampaignRecipient.Status.SENT,
                    business=campaign.business,
                    event_type=CampaignEvent.EventType.SENT,
                    event_details={'provider_message_id': ext_id, 'attempt': attempt_number},
                    event_timestamp=done_at,
                    update_fields_extra={
                        'attempt_count': attempt_number,
                        'sent_at': done_at,
                        'provider_message_id': ext_id,
                        'message': msg,
                        'dispatch_outcome': CampaignRecipient.DispatchOutcome.ACCEPTED,
                    },
                )
                CampaignSettings.objects.filter(business=campaign.business).update(
                    messages_sent_this_month=dj_models.F('messages_sent_this_month') + 1
                )
                cls._log_crm_activity(campaign, recipient)

            return 'SENT'

        # Classify error outcome
        outcome, retry_decision, error_code = cls._classify_dispatch_exception(caught_exc)
        logger.error(
            "Campaign dispatch failed for recipient #%d (%s) [outcome=%s]: %s",
            recipient_id, recipient.destination, outcome, caught_exc,
        )

        with transaction.atomic():
            CampaignDispatchAttempt.objects.filter(pk=attempt.id).update(
                completion_timestamp=done_at,
                outcome=outcome,
                error_code=error_code,
                error_details=str(caught_exc)[:1000],
                retry_decision=retry_decision,
            )

            # Ambiguous Timeout -> DO NOT RETRY! Record UNKNOWN outcome on PROCESSING row
            if outcome == CampaignRecipient.DispatchOutcome.UNKNOWN:
                locked_rec = CampaignRecipient.objects.select_for_update().get(pk=recipient_id)
                locked_rec.attempt_count = attempt_number
                locked_rec.dispatch_outcome = CampaignRecipient.DispatchOutcome.UNKNOWN
                locked_rec.error_code = error_code
                locked_rec.error_message = str(caught_exc)[:500]
                locked_rec.locked_at = None
                locked_rec.locked_by = ''
                locked_rec.lease_expires_at = None
                locked_rec.processing_token = ''
                locked_rec.next_retry_at = None
                locked_rec.save(update_fields=[
                    'attempt_count', 'dispatch_outcome', 'error_code', 'error_message',
                    'locked_at', 'locked_by', 'lease_expires_at', 'processing_token',
                    'next_retry_at', 'updated_at',
                ])
                CampaignEvent.objects.create(
                    business=campaign.business,
                    campaign=campaign,
                    recipient=locked_rec,
                    event_type=CampaignEvent.EventType.UNKNOWN_OUTCOME,
                    details={
                        'attempt': attempt_number,
                        'error_code': error_code,
                        'error': str(caught_exc)[:300],
                        'note': 'Provider timeout; auto-retry suppressed to prevent duplicate send.',
                    },
                )
                return 'UNKNOWN'

            # Retryable failure vs terminal failure
            locked_rec = CampaignRecipient.objects.select_for_update().get(pk=recipient_id)
            if (
                outcome == CampaignRecipient.DispatchOutcome.RETRYABLE_FAILURE
                and attempt_number < locked_rec.max_retries
            ):
                delay_minutes = 5 * (2 ** min(attempt_number - 1, 4))
                next_retry = done_at + timedelta(minutes=delay_minutes)
                CampaignRecipientStateMachine.transition(
                    recipient_id,
                    CampaignRecipient.Status.PENDING,
                    business=campaign.business,
                    event_type=CampaignEvent.EventType.RETRY_SCHEDULED,
                    event_details={'attempt': attempt_number, 'next_retry_at': str(next_retry), 'error': str(caught_exc)[:255]},
                    update_fields_extra={
                        'attempt_count': attempt_number,
                        'dispatch_outcome': outcome,
                        'error_code': error_code,
                        'error_message': str(caught_exc)[:500],
                        'next_retry_at': next_retry,
                    },
                )
                return 'FAILED_RETRYABLE'

            # Terminal failure or retries exhausted
            CampaignRecipientStateMachine.transition(
                recipient_id,
                CampaignRecipient.Status.FAILED,
                business=campaign.business,
                event_type=CampaignEvent.EventType.FAILED,
                event_details={'attempt': attempt_number, 'outcome': outcome, 'error_code': error_code, 'error': str(caught_exc)[:255]},
                event_timestamp=done_at,
                update_fields_extra={
                    'attempt_count': attempt_number,
                    'dispatch_outcome': outcome,
                    'error_code': error_code,
                    'error_message': str(caught_exc)[:500],
                    'failed_at': done_at,
                },
            )
            return 'FAILED'

    @classmethod
    def _classify_dispatch_exception(cls, exc: Exception) -> tuple[str, str, str]:
        """
        Classifies provider exceptions into DispatchOutcome, RetryDecision, and error_code.
        Timeouts / ambiguous network errors after POST must NOT be blindly retried!
        """
        Outcome = CampaignRecipient.DispatchOutcome
        Decision = CampaignDispatchAttempt.RetryDecision

        if isinstance(exc, (WhatsAppAmbiguousTimeoutError, MetaAmbiguousTimeoutError, requests.ReadTimeout)):
            return (Outcome.UNKNOWN, Decision.RECONCILE_REQUIRED, 'AMBIGUOUS_TIMEOUT')

        if isinstance(exc, requests.ConnectTimeout):
            return (Outcome.RETRYABLE_FAILURE, Decision.RETRY, 'CONNECT_TIMEOUT')

        if isinstance(exc, (WhatsAppAPIError, MetaAPIError)):
            status_code = getattr(exc, 'status_code', 0) or 0
            err_code = str(getattr(exc, 'error_code', '') or status_code or 'API_ERROR')
            if status_code in RETRYABLE_HTTP_STATUSES:
                return (Outcome.RETRYABLE_FAILURE, Decision.RETRY, err_code)
            if 400 <= status_code < 500:
                return (Outcome.REJECTED, Decision.DO_NOT_RETRY, err_code)
            if status_code == 0 and 'timeout' in str(exc).lower():
                return (Outcome.UNKNOWN, Decision.RECONCILE_REQUIRED, 'AMBIGUOUS_TIMEOUT')
            return (Outcome.RETRYABLE_FAILURE, Decision.RETRY, err_code)

        if isinstance(exc, ValueError):
            return (Outcome.REJECTED, Decision.DO_NOT_RETRY, 'VALIDATION_ERROR')

        if isinstance(exc, requests.RequestException):
            return (Outcome.UNKNOWN, Decision.RECONCILE_REQUIRED, type(exc).__name__.upper())

        return (Outcome.RETRYABLE_FAILURE, Decision.RETRY, type(exc).__name__.upper())

    @classmethod
    def _build_whatsapp_template_components(cls, campaign: Campaign, rendered_content: str) -> list:
        """Builds Meta WhatsApp template components from campaign params if provided."""
        params = campaign.whatsapp_template_params or []
        if not params:
            return []
        body_params = []
        for p in params:
            if isinstance(p, dict) and 'type' in p:
                body_params.append(p)
            else:
                body_params.append({'type': 'text', 'text': str(p)})
        return [{'type': 'body', 'parameters': body_params}]

    @classmethod
    def _resolve_or_create_conversation(cls, campaign: Campaign, recipient: CampaignRecipient) -> Optional[Conversation]:
        """Resolves or creates a Conversation in the Unified Inbox for the campaign recipient."""
        business = campaign.business
        connection = campaign.channel_connection

        contact = recipient.contact
        if not contact:
            if recipient.customer and recipient.customer.contact:
                contact = recipient.customer.contact
            elif recipient.lead and recipient.lead.contact:
                contact = recipient.lead.contact
            else:
                name = (
                    (recipient.customer.full_name if recipient.customer else '') or
                    (recipient.lead.contact_name if recipient.lead else '') or
                    'Recipient'
                )
                contact = Contact.objects.create(
                    business=business,
                    full_name=name,
                    phone_number=recipient.destination if campaign.channel_type == 'WHATSAPP' else '',
                    source='CAMPAIGN',
                )
                recipient.contact = contact
                recipient.save(update_fields=['contact'])

        conv = Conversation.objects.filter(
            business=business,
            contact=contact,
            channel_connection=connection,
        ).first()

        if not conv:
            conv = Conversation.objects.create(
                business=business,
                channel_connection=connection,
                contact=contact,
                channel_type=campaign.channel_type,
                external_conversation_id=recipient.destination,
                status=Conversation.Status.OPEN,
                subject=f"Campaign: {campaign.name}",
            )

        return conv

    @classmethod
    def _log_crm_activity(cls, campaign: Campaign, recipient: CampaignRecipient) -> None:
        """Records an outbound campaign activity in CRM customer/lead history."""
        from apps.crm.models import CRMActivity

        desc = f"Campaign message '{campaign.name}' sent via {campaign.get_channel_type_display()}."
        CRMActivity.objects.create(
            business=campaign.business,
            customer=recipient.customer,
            lead=recipient.lead,
            activity_type=CRMActivity.ActivityType.OTHER,
            subject=f"Campaign Outbound: {campaign.name}",
            description=desc,
            performed_by=campaign.created_by,
            activity_date=timezone.now(),
        )

    @classmethod
    def _dispatch_campaign_automation_event(cls, campaign: Campaign, event_name: str) -> None:
        cls._dispatch_campaign_automation_event_by_id(campaign.id, event_name)

    @classmethod
    def _dispatch_campaign_automation_event_by_id(cls, campaign_id: int, event_name: str) -> None:
        try:
            campaign = Campaign.objects.only('id', 'business_id', 'name').filter(pk=campaign_id).first()
            if not campaign:
                return
            from apps.campaigns.signals import _dispatch_campaign_event
            _dispatch_campaign_event(
                business_id=campaign.business_id,
                event_type=event_name,
                payload={'campaign_id': campaign.id, 'campaign_name': campaign.name},
            )
        except Exception as exc:
            logger.warning("Failed triggering automation event %s for campaign #%d: %s", event_name, campaign_id, exc)
