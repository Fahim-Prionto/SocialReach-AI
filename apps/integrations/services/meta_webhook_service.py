"""
Unified Meta Webhook Service.

Orchestrates HMAC-SHA256 signature verification, deduplication, and event routing
for Facebook Pages, Messenger, and Instagram Professional accounts.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any, Optional

from django.conf import settings
from django.utils import timezone

from apps.integrations.models import ChannelConnection
from apps.integrations.services.messenger_service import MessengerService
from apps.integrations.services.instagram_service import InstagramService
from apps.unified_inbox.models import WebhookEvent

logger = logging.getLogger(__name__)


def validate_meta_signature(raw_body: bytes, signature_header: str, app_secret: str) -> bool:
    """
    Validates X-Hub-Signature-256 using constant-time comparison.
    Format: 'sha256=<hex_digest>'
    """
    if not app_secret:
        logger.warning("No META_APP_SECRET configured; skipping signature validation.")
        return False
    if not signature_header or not signature_header.startswith('sha256='):
        return False

    expected_sig = signature_header[len('sha256='):]
    computed = hmac.new(
        app_secret.encode('utf-8'),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(computed, expected_sig)


class MetaWebhookService:
    """Parses and routes Meta webhook payloads to appropriate channel handlers."""

    @classmethod
    def process_webhook_event(cls, webhook_event: WebhookEvent) -> None:
        """
        Executes idempotent processing of a stored WebhookEvent.
        """
        webhook_event.processing_status = WebhookEvent.Status.PROCESSING
        webhook_event.save(update_fields=['processing_status'])

        payload = webhook_event.payload
        obj_type = payload.get('object', '')

        try:
            if obj_type == 'page':
                cls._process_page_event(payload, webhook_event)
            elif obj_type == 'instagram':
                cls._process_instagram_event(payload, webhook_event)
            elif obj_type == 'whatsapp_business_account':
                # Route to WhatsApp service if received at unified endpoint
                from apps.whatsapp.services.webhook_service import WhatsAppWebhookService
                WhatsAppWebhookService.process_webhook_event(webhook_event)
                return
            else:
                logger.info("Ignored unsupported Meta webhook object type: %s", obj_type)
                webhook_event.mark_ignored()
                webhook_event.save(update_fields=['processing_status', 'processed_at'])
                return

            webhook_event.mark_processed()
            webhook_event.save(update_fields=['processing_status', 'processed_at'])

        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            webhook_event.mark_failed(error_msg)
            webhook_event.save(update_fields=['processing_status', 'last_error', 'retry_count'])
            logger.error("Failed to process Meta WebhookEvent #%d: %s", webhook_event.pk, error_msg)
            raise

    @classmethod
    def _process_page_event(cls, payload: dict[str, Any], webhook_event: WebhookEvent) -> None:
        """Process Facebook Page messaging events."""
        entries = payload.get('entry', [])
        for entry in entries:
            page_id = str(entry.get('id', ''))
            # Associate webhook event with channel connection if not yet set
            conn = webhook_event.channel_connection
            if not conn and page_id:
                conn = ChannelConnection.objects.filter(
                    channel_type=ChannelConnection.ChannelType.FACEBOOK,
                    external_account_id=page_id,
                ).select_related('business').first()
                if conn:
                    webhook_event.channel_connection = conn
                    webhook_event.business = conn.business
                    webhook_event.save(update_fields=['channel_connection', 'business'])

            target_business = webhook_event.business or (conn.business if conn else None)
            from apps.businesses.schema_manager import tenant_schema_context

            messaging_events = entry.get('messaging', [])
            with tenant_schema_context(target_business):
                for msg_event in messaging_events:
                    try:
                        MessengerService.process_inbound_messaging_event(msg_event, page_id)
                    except Exception as exc:
                        logger.error("Error processing Facebook messaging event: %s", exc)

    @classmethod
    def _process_instagram_event(cls, payload: dict[str, Any], webhook_event: WebhookEvent) -> None:
        """Process Instagram messaging events."""
        entries = payload.get('entry', [])
        for entry in entries:
            ig_account_id = str(entry.get('id', ''))
            conn = webhook_event.channel_connection
            if not conn and ig_account_id:
                conn = ChannelConnection.objects.filter(
                    channel_type=ChannelConnection.ChannelType.INSTAGRAM,
                    external_account_id=ig_account_id,
                ).select_related('business').first()
                if conn:
                    webhook_event.channel_connection = conn
                    webhook_event.business = conn.business
                    webhook_event.save(update_fields=['channel_connection', 'business'])

            target_business = webhook_event.business or (conn.business if conn else None)
            from apps.businesses.schema_manager import tenant_schema_context

            messaging_events = entry.get('messaging', [])
            with tenant_schema_context(target_business):
                for msg_event in messaging_events:
                    try:
                        InstagramService.process_inbound_messaging_event(msg_event, ig_account_id)
                    except Exception as exc:
                        logger.error("Error processing Instagram messaging event: %s", exc)
