"""
WhatsApp delivery status update service.
Processes status webhook events and updates Message delivery state + linked CampaignRecipients
with deduplication, out-of-order protection, and transactional safety.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from django.utils import timezone

from apps.unified_inbox.models import Message, MessageStatusEvent

logger = logging.getLogger(__name__)

_DELIVERY_RANK = {
    Message.DeliveryStatus.RECEIVED: 0,
    Message.DeliveryStatus.QUEUED: 0,
    Message.DeliveryStatus.SENT: 1,
    Message.DeliveryStatus.DELIVERED: 2,
    Message.DeliveryStatus.READ: 3,
}


class WhatsAppStatusService:
    """Processes 'statuses' entries from WhatsApp webhook payloads."""

    STATUS_MAP = {
        'sent': Message.DeliveryStatus.SENT,
        'delivered': Message.DeliveryStatus.DELIVERED,
        'read': Message.DeliveryStatus.READ,
        'failed': Message.DeliveryStatus.FAILED,
    }

    @staticmethod
    @transaction.atomic
    def process_status_update(
        status_payload: dict,
        channel_connection,
    ) -> None:
        """
        Handle a single status object from the webhook 'statuses' array.
        Idempotent, out-of-order safe, and propagates state to CampaignRecipient.
        """
        external_message_id = status_payload.get('id', '')
        raw_status = status_payload.get('status', '').lower()
        timestamp_epoch = status_payload.get('timestamp')

        if not external_message_id or not channel_connection:
            return

        # Parse timestamp
        try:
            ts = datetime.fromtimestamp(int(timestamp_epoch), tz=dt_timezone.utc)
        except (TypeError, ValueError, OSError):
            ts = timezone.now()

        # Find the message under row lock
        try:
            msg = Message.objects.select_for_update().get(
                external_message_id=external_message_id,
                business=channel_connection.business,
            )
        except Message.DoesNotExist:
            logger.debug(
                "Status update for unknown external_message_id %s — skipping.",
                external_message_id,
            )
            return

        # Map to internal status
        new_status = WhatsAppStatusService.STATUS_MAP.get(raw_status)
        if not new_status:
            logger.debug("Unknown WhatsApp status '%s' — skipping.", raw_status)
            return

        # Deduplicate identical webhook status events
        if MessageStatusEvent.objects.filter(
            message=msg,
            external_status=raw_status,
            event_timestamp=ts,
        ).exists():
            logger.debug("Duplicate status event (%s @ %s) for msg #%d — skipping.", raw_status, ts, msg.pk)
            return

        # Persist immutable status event record
        errors = status_payload.get('errors') or []
        first_err = errors[0] if errors and isinstance(errors[0], dict) else {}
        MessageStatusEvent.objects.create(
            message=msg,
            external_status=raw_status,
            event_timestamp=ts,
            error_code=str(first_err.get('code', '')) if first_err else '',
            error_details=first_err.get('title', '') if first_err else '',
            raw_event=status_payload,
        )

        # Enforce monotonic progression so stale events cannot downgrade message status
        current_status = msg.delivery_status
        allow_message_update = True
        if new_status == Message.DeliveryStatus.FAILED:
            if current_status in (Message.DeliveryStatus.DELIVERED, Message.DeliveryStatus.READ, Message.DeliveryStatus.FAILED):
                allow_message_update = False
        else:
            cur_rank = _DELIVERY_RANK.get(current_status, -1)
            new_rank = _DELIVERY_RANK.get(new_status, -1)
            if current_status == Message.DeliveryStatus.FAILED or new_rank <= cur_rank:
                allow_message_update = False

        if allow_message_update:
            update_fields = ['delivery_status']
            msg.delivery_status = new_status
            if new_status == Message.DeliveryStatus.SENT and not msg.sent_at:
                msg.sent_at = ts
                update_fields.append('sent_at')
            elif new_status == Message.DeliveryStatus.DELIVERED:
                if not msg.delivered_at:
                    msg.delivered_at = ts
                    update_fields.append('delivered_at')
            elif new_status == Message.DeliveryStatus.READ:
                if not msg.read_at:
                    msg.read_at = ts
                    update_fields.append('read_at')
                if not msg.delivered_at:
                    msg.delivered_at = ts
                    update_fields.append('delivered_at')
            elif new_status == Message.DeliveryStatus.FAILED:
                msg.failed_at = ts
                update_fields.append('failed_at')
                if first_err:
                    msg.error_code = str(first_err.get('code', ''))
                    msg.error_message = first_err.get('title', '')
                    update_fields += ['error_code', 'error_message']

            msg.save(update_fields=update_fields)

        # Propagate status update to linked CampaignRecipient safely via StateMachine
        WhatsAppStatusService._sync_campaign_recipient(msg, new_status, ts, first_err)

        logger.debug("Message #%d status processed → %s", msg.pk, new_status)

    @staticmethod
    def _sync_campaign_recipient(msg: Message, new_status: str, ts: datetime, first_err: dict) -> None:
        try:
            from apps.campaigns.models import CampaignEvent, CampaignRecipient
            from apps.campaigns.services.state_machine import (
                CampaignRecipientStateMachine,
                InvalidRecipientTransitionError,
            )

            recipient = CampaignRecipient.objects.filter(
                business=msg.business,
                message=msg,
            ).first()
            if not recipient and msg.external_message_id:
                recipient = CampaignRecipient.objects.filter(
                    business=msg.business,
                    provider_message_id=msg.external_message_id,
                ).first()
            if not recipient:
                return

            status_map = {
                Message.DeliveryStatus.DELIVERED: (CampaignRecipient.Status.DELIVERED, CampaignEvent.EventType.DELIVERED),
                Message.DeliveryStatus.READ: (CampaignRecipient.Status.READ, CampaignEvent.EventType.READ),
                Message.DeliveryStatus.FAILED: (CampaignRecipient.Status.FAILED, CampaignEvent.EventType.FAILED),
            }
            mapping = status_map.get(new_status)
            if not mapping:
                return
            target_status, event_type = mapping

            extra = {}
            details = {'external_message_id': msg.external_message_id, 'source': 'webhook'}
            if target_status == CampaignRecipient.Status.FAILED:
                extra['dispatch_outcome'] = CampaignRecipient.DispatchOutcome.REJECTED
                if first_err:
                    extra['error_code'] = str(first_err.get('code', ''))[:100]
                    extra['error_message'] = (first_err.get('title', '') or 'Provider async delivery failure')[:500]
                    details['error_code'] = extra['error_code']
                    details['error'] = extra['error_message']

            try:
                CampaignRecipientStateMachine.transition(
                    recipient.id,
                    target_status,
                    business=msg.business,
                    event_type=event_type,
                    event_details=details,
                    event_timestamp=ts,
                    update_fields_extra=extra or None,
                    allow_same_noop=True,
                )
            except InvalidRecipientTransitionError as exc:
                logger.debug("Skipped non-monotonic campaign recipient #%d transition: %s", recipient.id, exc)
        except Exception as exc:
            logger.warning("Failed syncing campaign recipient from webhook for msg #%d: %s", msg.pk, exc)
