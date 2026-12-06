"""
Centralized state machine for CampaignRecipient status transitions.
Prevents invalid backwards transitions, guards against overwriting terminal states,
protects concurrent updates with row-level locks, and writes immutable audit events.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.campaigns.models import Campaign, CampaignEvent, CampaignRecipient

logger = logging.getLogger(__name__)


class InvalidRecipientTransitionError(ValueError):
    """Raised when an invalid CampaignRecipient status transition is attempted."""


class CampaignRecipientStateMachine:
    """Enforces safe, atomic state transitions for CampaignRecipient records."""

    Status = CampaignRecipient.Status
    Outcome = CampaignRecipient.DispatchOutcome

    ALLOWED_TRANSITIONS: Dict[str, set[str]] = {
        Status.PENDING: {
            Status.PROCESSING,
            Status.SKIPPED,
            Status.CANCELLED,
            Status.FAILED,
        },
        Status.PROCESSING: {
            Status.SENT,
            Status.FAILED,
            Status.PENDING,      # Only allowed for retryable failure / non-unknown lease recovery
            Status.SKIPPED,
            Status.CANCELLED,
        },
        Status.SENT: {
            Status.DELIVERED,
            Status.READ,
            Status.FAILED,       # Provider async webhook failure after acceptance
        },
        Status.DELIVERED: {
            Status.READ,
        },
        Status.READ: set(),
        Status.FAILED: set(),
        Status.SKIPPED: set(),
        Status.CANCELLED: set(),
    }

    STATUS_RANK: Dict[str, int] = {
        Status.PENDING: 0,
        Status.PROCESSING: 1,
        Status.SENT: 2,
        Status.DELIVERED: 3,
        Status.READ: 4,
    }

    TERMINAL_STATUSES = {
        Status.READ,
        Status.FAILED,
        Status.SKIPPED,
        Status.CANCELLED,
    }

    @classmethod
    def can_transition(cls, current_status: str, target_status: str) -> bool:
        if current_status == target_status:
            return False
        return target_status in cls.ALLOWED_TRANSITIONS.get(current_status, set())

    @classmethod
    @transaction.atomic
    def transition(
        cls,
        recipient_id: int,
        target_status: str,
        *,
        business=None,
        actor=None,
        event_type: Optional[str] = None,
        event_details: Optional[Dict[str, Any]] = None,
        event_timestamp=None,
        update_fields_extra: Optional[Dict[str, Any]] = None,
        allow_same_noop: bool = False,
        allow_unknown_recovery: bool = False,
    ) -> Optional[CampaignRecipient]:
        """
        Atomically transitions a CampaignRecipient under select_for_update().
        Validates tenant ownership if *business* is provided.
        """
        qs = CampaignRecipient.objects.select_for_update()
        if business is not None:
            qs = qs.filter(business=business)
        recipient = qs.filter(pk=recipient_id).first()
        if not recipient:
            return None

        current_status = recipient.status
        if current_status == target_status:
            if allow_same_noop:
                return recipient
            raise InvalidRecipientTransitionError(
                f"Recipient #{recipient.id} is already in {current_status}."
            )

        if not cls.can_transition(current_status, target_status):
            raise InvalidRecipientTransitionError(
                f"Invalid CampaignRecipient #{recipient.id} transition: {current_status} -> {target_status}."
            )

        # Prevent resetting an ambiguous UNKNOWN dispatch outcome back to PENDING blindly
        if (
            current_status == cls.Status.PROCESSING
            and target_status == cls.Status.PENDING
            and recipient.dispatch_outcome == cls.Outcome.UNKNOWN
            and not allow_unknown_recovery
        ):
            raise InvalidRecipientTransitionError(
                f"Recipient #{recipient.id} has UNKNOWN provider outcome and cannot be reset to PENDING."
            )

        # Monotonic timestamp guard for webhook-driven delivery/read updates
        if event_timestamp is not None and recipient.last_status_event_at is not None:
            if (
                current_status in (cls.Status.SENT, cls.Status.DELIVERED)
                and target_status in (cls.Status.DELIVERED, cls.Status.READ)
                and event_timestamp < recipient.last_status_event_at
            ):
                if allow_same_noop:
                    return recipient
                raise InvalidRecipientTransitionError(
                    f"Stale status event timestamp ({event_timestamp}) older than last event ({recipient.last_status_event_at})."
                )

        now = timezone.now()
        recipient.status = target_status
        fields_to_update = ['status', 'updated_at']

        if update_fields_extra:
            for field_name, field_val in update_fields_extra.items():
                setattr(recipient, field_name, field_val)
                if field_name not in fields_to_update:
                    fields_to_update.append(field_name)

        if event_timestamp is not None:
            recipient.last_status_event_at = event_timestamp
            if 'last_status_event_at' not in fields_to_update:
                fields_to_update.append('last_status_event_at')

        if target_status == cls.Status.DELIVERED and not recipient.delivered_at:
            recipient.delivered_at = event_timestamp or now
            if 'delivered_at' not in fields_to_update:
                fields_to_update.append('delivered_at')
        elif target_status == cls.Status.READ:
            if not recipient.read_at:
                recipient.read_at = event_timestamp or now
                if 'read_at' not in fields_to_update:
                    fields_to_update.append('read_at')
            if not recipient.delivered_at:
                recipient.delivered_at = event_timestamp or now
                if 'delivered_at' not in fields_to_update:
                    fields_to_update.append('delivered_at')
        elif target_status == cls.Status.FAILED and not recipient.failed_at:
            recipient.failed_at = event_timestamp or now
            if 'failed_at' not in fields_to_update:
                fields_to_update.append('failed_at')
        elif target_status == cls.Status.CANCELLED and not recipient.cancelled_at:
            recipient.cancelled_at = now
            if 'cancelled_at' not in fields_to_update:
                fields_to_update.append('cancelled_at')

        # Clear processing lease whenever leaving PROCESSING
        if current_status == cls.Status.PROCESSING and target_status != cls.Status.PROCESSING:
            recipient.locked_at = None
            recipient.locked_by = ''
            recipient.lease_expires_at = None
            recipient.processing_token = ''
            for f in ('locked_at', 'locked_by', 'lease_expires_at', 'processing_token'):
                if f not in fields_to_update:
                    fields_to_update.append(f)

        recipient.save(update_fields=fields_to_update)

        # Counter updates strictly synced on valid transitions only
        if target_status == cls.Status.SENT and current_status == cls.Status.PROCESSING:
            Campaign.objects.filter(id=recipient.campaign_id).update(sent_count=F('sent_count') + 1)
        elif target_status == cls.Status.DELIVERED and current_status == cls.Status.SENT:
            Campaign.objects.filter(id=recipient.campaign_id).update(delivered_count=F('delivered_count') + 1)
        elif target_status == cls.Status.READ:
            if current_status == cls.Status.SENT:
                Campaign.objects.filter(id=recipient.campaign_id).update(
                    delivered_count=F('delivered_count') + 1,
                    read_count=F('read_count') + 1,
                )
            elif current_status == cls.Status.DELIVERED:
                Campaign.objects.filter(id=recipient.campaign_id).update(read_count=F('read_count') + 1)
        elif target_status == cls.Status.FAILED:
            Campaign.objects.filter(id=recipient.campaign_id).update(failed_count=F('failed_count') + 1)
        elif target_status == cls.Status.SKIPPED:
            Campaign.objects.filter(id=recipient.campaign_id).update(skipped_count=F('skipped_count') + 1)

        if event_type:
            CampaignEvent.objects.create(
                business_id=recipient.business_id,
                campaign_id=recipient.campaign_id,
                recipient=recipient,
                actor=actor,
                event_type=event_type,
                details=event_details or {},
            )

        return recipient
