"""
WhatsApp webhook orchestration service.

Validates HMAC-SHA256 signatures and routes events to the correct handlers.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import WebhookEvent
from apps.whatsapp.services.message_service import WhatsAppMessageService
from apps.whatsapp.services.status_service import WhatsAppStatusService

logger = logging.getLogger(__name__)


def validate_signature(raw_body: bytes, signature_header: str, app_secret: str) -> bool:
    """
    Verify the X-Hub-Signature-256 header using HMAC-SHA256.
    Uses constant-time comparison to prevent timing attacks.

    signature_header format: 'sha256=<hex-digest>'
    """
    if not app_secret:
        logger.warning("No app secret configured — skipping signature validation.")
        return False
    if not signature_header or not signature_header.startswith('sha256='):
        return False
    expected_hex = signature_header[len('sha256='):]
    computed = hmac.new(
        app_secret.encode('utf-8'),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(computed, expected_hex)


class WhatsAppWebhookService:
    """Routes a WebhookEvent to the appropriate handler."""

    @staticmethod
    def _find_channel_connection(payload: dict[str, Any]) -> ChannelConnection | None:
        """
        Try to identify the ChannelConnection from the payload's phone_number_id.
        Returns None if no matching connection is found.
        """
        try:
            entries = payload.get('entry', [])
            for entry in entries:
                for change in entry.get('changes', []):
                    value = change.get('value', {})
                    metadata = value.get('metadata', {})
                    phone_number_id = metadata.get('phone_number_id', '')
                    if phone_number_id:
                        return ChannelConnection.objects.filter(
                            external_phone_number_id=phone_number_id,
                            status=ChannelConnection.Status.CONNECTED,
                        ).select_related('business').first()
        except Exception as exc:
            logger.warning("Error extracting phone_number_id from payload: %s", exc)
        return None

    @classmethod
    def process_webhook_event(cls, webhook_event: WebhookEvent) -> None:
        """
        Process a single WebhookEvent synchronously.
        Updates the event's processing_status when done.
        """
        webhook_event.processing_status = WebhookEvent.Status.PROCESSING
        webhook_event.save(update_fields=['processing_status'])

        payload = webhook_event.payload
        try:
            # Determine which ChannelConnection this belongs to
            conn = cls._find_channel_connection(payload) or webhook_event.channel_connection
            if conn:
                webhook_event.channel_connection = conn
                webhook_event.business = conn.business
                webhook_event.save(update_fields=['channel_connection', 'business'])

            target_business = webhook_event.business or (conn.business if conn else None)
            from apps.businesses.schema_manager import tenant_schema_context

            with tenant_schema_context(target_business):
                # Process each entry / change
                for entry in payload.get('entry', []):
                    for change in entry.get('changes', []):
                        if change.get('field') != 'messages':
                            continue
                        value = change.get('value', {})

                        # Inbound messages
                        for message_payload in value.get('messages', []):
                            try:
                                WhatsAppMessageService.process_inbound_message(
                                    message_payload=message_payload,
                                    channel_connection=conn,
                                )
                            except Exception as exc:
                                logger.error(
                                    "Error processing inbound message in event #%d: %s",
                                    webhook_event.pk, type(exc).__name__,
                                )

                        # Status updates
                        for status_payload in value.get('statuses', []):
                            if conn:
                                try:
                                    WhatsAppStatusService.process_status_update(
                                        status_payload=status_payload,
                                        channel_connection=conn,
                                    )
                                except Exception as exc:
                                    logger.error(
                                        "Error processing status update in event #%d: %s",
                                        webhook_event.pk, type(exc).__name__,
                                    )

            webhook_event.mark_processed()
            webhook_event.save(update_fields=['processing_status', 'processed_at'])

        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            webhook_event.mark_failed(error_msg)
            webhook_event.save(update_fields=['processing_status', 'last_error', 'retry_count'])
            logger.error(
                "Failed to process WebhookEvent #%d: %s",
                webhook_event.pk, type(exc).__name__,
            )
            raise
