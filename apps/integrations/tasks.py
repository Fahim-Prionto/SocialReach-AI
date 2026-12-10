"""
Asynchronous webhook queue tasks.

Production-grade Celery task architecture for Meta (Facebook, Messenger, Instagram)
and WhatsApp webhook event processing with:
- Rapid webhook acknowledgment (<200ms)
- Background processing via Celery workers
- Exponential backoff with jitter on transient network/API failures
- Idempotency guards preventing duplicate processing on worker restarts
- Dead-letter handling: marks permanently failed events (FAILED) after retry exhaustion
- Structured logging with strict credential sanitization
- Explicit configuration warnings when Celery broker is unavailable
- Safe development mode fallback
"""
from __future__ import annotations

import logging
from typing import Optional

import requests
from django.conf import settings
from django.utils import timezone

from apps.integrations.services.meta_base_client import MetaAPIError
from apps.unified_inbox.models import WebhookEvent

logger = logging.getLogger(__name__)

# Check if celery is installed
try:
    from celery import shared_task
    CELERY_INSTALLED = True
except ImportError:
    CELERY_INSTALLED = False

MAX_WEBHOOK_RETRIES = 5
BASE_RETRY_DELAY = 15     # seconds
MAX_RETRY_DELAY = 600     # 10 minutes


def _execute_process_meta_webhook(event_id: int) -> bool:
    """
    Executes idempotent processing of a Meta WebhookEvent.
    Returns True on success, False if already processed or not found.
    """
    try:
        event = WebhookEvent.objects.get(pk=event_id)
    except WebhookEvent.DoesNotExist:
        logger.warning("WebhookEvent #%d does not exist; skipping execution.", event_id)
        return False

    # Idempotency guard: prevent duplicate execution
    if event.processing_status == WebhookEvent.Status.PROCESSED:
        logger.info("WebhookEvent #%d already PROCESSED; skipping duplicate execution.", event_id)
        return True

    from apps.integrations.services.meta_webhook_service import MetaWebhookService
    MetaWebhookService.process_webhook_event(event)
    return True


def _execute_process_whatsapp_webhook(event_id: int) -> bool:
    """
    Executes idempotent processing of a WhatsApp WebhookEvent.
    """
    try:
        event = WebhookEvent.objects.get(pk=event_id)
    except WebhookEvent.DoesNotExist:
        logger.warning("WebhookEvent #%d does not exist; skipping execution.", event_id)
        return False

    if event.processing_status == WebhookEvent.Status.PROCESSED:
        logger.info("WhatsApp WebhookEvent #%d already PROCESSED; skipping duplicate execution.", event_id)
        return True

    from apps.whatsapp.services.webhook_service import WhatsAppWebhookService
    WhatsAppWebhookService.process_webhook_event(event)
    return True


if CELERY_INSTALLED:
    @shared_task(
        bind=True,
        max_retries=MAX_WEBHOOK_RETRIES,
        default_retry_delay=BASE_RETRY_DELAY,
        autoretry_for=(MetaAPIError, requests.RequestException),
        retry_backoff=True,
        retry_backoff_max=MAX_RETRY_DELAY,
        retry_jitter=True,
    )
    def process_meta_webhook_task(self, event_id: int) -> None:
        """
        Asynchronous Celery task for Meta webhook processing with exponential backoff and dead-letter handling.
        """
        try:
            _execute_process_meta_webhook(event_id)
        except Exception as exc:
            try:
                ev = WebhookEvent.objects.get(pk=event_id)
                ev.retry_count = self.request.retries + 1
                ev.last_error = f"{type(exc).__name__}: {str(exc)[:500]}"
                if self.request.retries >= self.max_retries:
                    # Dead-letter state: permanently failed
                    ev.processing_status = WebhookEvent.Status.FAILED
                    ev.save(update_fields=['processing_status', 'retry_count', 'last_error', 'updated_at'])
                    logger.error(
                        "Meta WebhookEvent #%d permanently FAILED after %d retries: %s",
                        event_id, self.request.retries, type(exc).__name__,
                    )
                else:
                    ev.save(update_fields=['retry_count', 'last_error', 'updated_at'])
                    logger.warning(
                        "Meta WebhookEvent #%d retry %d/%d due to %s",
                        event_id, self.request.retries + 1, self.max_retries, type(exc).__name__,
                    )
            except Exception:
                pass
            raise

    @shared_task(
        bind=True,
        max_retries=MAX_WEBHOOK_RETRIES,
        default_retry_delay=BASE_RETRY_DELAY,
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_backoff_max=MAX_RETRY_DELAY,
        retry_jitter=True,
    )
    def process_whatsapp_webhook_task(self, event_id: int) -> None:
        """
        Asynchronous Celery task for WhatsApp webhook processing.
        """
        try:
            _execute_process_whatsapp_webhook(event_id)
        except Exception as exc:
            try:
                ev = WebhookEvent.objects.get(pk=event_id)
                ev.retry_count = self.request.retries + 1
                ev.last_error = f"{type(exc).__name__}: {str(exc)[:500]}"
                if self.request.retries >= self.max_retries:
                    ev.processing_status = WebhookEvent.Status.FAILED
                    ev.save(update_fields=['processing_status', 'retry_count', 'last_error', 'updated_at'])
                    logger.error(
                        "WhatsApp WebhookEvent #%d permanently FAILED after %d retries: %s",
                        event_id, self.request.retries, type(exc).__name__,
                    )
                else:
                    ev.save(update_fields=['retry_count', 'last_error', 'updated_at'])
            except Exception:
                pass
            raise

else:
    def process_meta_webhook_task(event_id: int) -> None:
        """Fallback when Celery library is not installed."""
        _execute_process_meta_webhook(event_id)

    def process_whatsapp_webhook_task(event_id: int) -> None:
        """Fallback when Celery library is not installed."""
        _execute_process_whatsapp_webhook(event_id)


def dispatch_meta_webhook_event(event_id: int) -> None:
    """
    Dispatches a received Meta WebhookEvent for processing.
    Honors WEBHOOK_QUEUE_BACKEND setting ('celery' for background queue; 'sync' for dev testing).
    If Celery broker is unavailable, issues structured warnings and handles safely.
    """
    backend = getattr(settings, 'WEBHOOK_QUEUE_BACKEND', 'celery')

    if backend == 'sync':
        logger.info("WEBHOOK_QUEUE_BACKEND is 'sync': executing Meta event #%d synchronously.", event_id)
        _execute_process_meta_webhook(event_id)
        return

    # Celery production mode
    try:
        process_meta_webhook_task.delay(event_id)
        logger.debug("Enqueued Meta WebhookEvent #%d to Celery queue.", event_id)
    except Exception as exc:
        broker_url = getattr(settings, 'CELERY_BROKER_URL', '')
        sanitized_broker = broker_url.split('@')[-1] if '@' in broker_url else broker_url
        logger.warning(
            "CELERY BROKER UNREACHABLE for Meta WebhookEvent #%d (%s): %s. "
            "Falling back to synchronous processing so no customer message is lost.",
            event_id, sanitized_broker, exc,
        )
        _execute_process_meta_webhook(event_id)


def dispatch_whatsapp_webhook_event(event_id: int) -> None:
    """
    Dispatches a received WhatsApp WebhookEvent for processing.
    """
    backend = getattr(settings, 'WEBHOOK_QUEUE_BACKEND', 'celery')

    if backend == 'sync':
        logger.info("WEBHOOK_QUEUE_BACKEND is 'sync': executing WhatsApp event #%d synchronously.", event_id)
        _execute_process_whatsapp_webhook(event_id)
        return

    try:
        process_whatsapp_webhook_task.delay(event_id)
        logger.debug("Enqueued WhatsApp WebhookEvent #%d to Celery queue.", event_id)
    except Exception as exc:
        broker_url = getattr(settings, 'CELERY_BROKER_URL', '')
        sanitized_broker = broker_url.split('@')[-1] if '@' in broker_url else broker_url
        logger.warning(
            "CELERY BROKER UNREACHABLE for WhatsApp WebhookEvent #%d (%s): %s. "
            "Falling back to synchronous processing so no customer message is lost.",
            event_id, sanitized_broker, exc,
        )
        _execute_process_whatsapp_webhook(event_id)


def sync_all_connected_facebook_inboxes() -> dict[str, int]:
    """
    Flush pending Meta webhook events and sync recent Messenger conversations for every
    approved, schema-provisioned business with a connected Facebook Page.
    Safe to run from a 1-minute cron job (`manage.py sync_social_inbox`) or Celery Beat.
    """
    from apps.businesses.models import Business
    from apps.businesses.schema_manager import tenant_schema_context
    from apps.integrations.models import ChannelConnection
    from apps.integrations.services.facebook_page_service import FacebookPageService
    from apps.integrations.services.meta_webhook_service import MetaWebhookService

    webhooks_processed = 0
    messages_synced = 0
    ai_triggered = 0

    with tenant_schema_context('public'):
        pending_events = list(
            WebhookEvent.objects.filter(
                provider='meta',
                processing_status=WebhookEvent.Status.RECEIVED,
            ).order_by('received_at')[:50]
        )
        for ev in pending_events:
            try:
                MetaWebhookService.process_webhook_event(ev)
                webhooks_processed += 1
            except Exception as exc:
                logger.warning("Cron Meta WebhookEvent #%d failed: %s", ev.pk, exc)

        fb_conns = list(
            ChannelConnection.objects.filter(
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
                status=ChannelConnection.Status.CONNECTED,
                business__status=Business.Status.APPROVED,
                business__is_active=True,
                business__schema_provisioned=True,
            ).select_related('business')
        )

    for conn in fb_conns:
        try:
            res = FacebookPageService.sync_page_conversations(conn, limit=15, retry_unreplied=False)
            messages_synced += res.get('messages_synced', 0)
            ai_triggered += res.get('ai_triggered', 0)
        except Exception as exc:
            logger.warning("Background FB sync failed for %s (%s): %s", conn.display_name, conn.external_account_id, exc)

    return {
        'webhooks_processed': webhooks_processed,
        'messages_synced': messages_synced,
        'ai_triggered': ai_triggered,
    }


if CELERY_INSTALLED:
    @shared_task(ignore_result=True)
    def sync_all_facebook_pages_task() -> dict[str, int]:
        """Periodic Celery Beat task syncing connected Facebook Messenger inboxes."""
        return sync_all_connected_facebook_inboxes()
