"""
Celery background tasks for the AI Intelligence Engine.
Ensures asynchronous message analysis, intent classification, reply generation,
and safe auto-reply dispatch without blocking incoming webhook delivery.
"""
from __future__ import annotations

import logging
from typing import Optional

from django.conf import settings
from django.db import transaction

from apps.unified_inbox.models import Message

logger = logging.getLogger(__name__)

# Verify Celery availability
try:
    from celery import shared_task
    CELERY_AVAILABLE = True
except ImportError:
    CELERY_AVAILABLE = False

    def shared_task(*args, **kwargs):
        def decorator(f):
            return f
        return decorator


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    autoretry_for=(),
)
def process_inbound_ai_task(self, message_id: int) -> bool:
    """
    Asynchronous Celery task to process an inbound message through the AI Intelligence Engine.
    Guarantees:
    - Idempotency: checks if AIMessageAnalysis already exists for this message.
    - Safety: auto-reply suppression when AI disabled or handover active.
    - Transient retry: retries with exponential backoff on temporary network / rate-limit failures.
    - Non-blocking: webhook acknowledgment is completed before this task runs.
    """
    try:
        message = Message.objects.select_related('conversation', 'business').get(pk=message_id)
    except Message.DoesNotExist:
        logger.warning("Message #%d does not exist for AI task processing; skipping.", message_id)
        return False

    from apps.ai_assistant.models import AIMessageAnalysis
    # 1. Idempotency check
    if AIMessageAnalysis.objects.filter(message=message).exists():
        logger.info("Message #%d already has AI analysis record — skipping duplicate processing.", message_id)
        return True

    from apps.ai_assistant.services.ai_engine import AIEngine
    from apps.ai_assistant.providers.openai_provider import OpenAIProviderError

    try:
        AIEngine.process_inbound_message(message)
        logger.info("AI processing task completed successfully for message #%d.", message_id)
        return True
    except OpenAIProviderError as exc:
        if exc.category in ('RATE_LIMIT', 'TIMEOUT', 'UNAVAILABLE'):
            retries = getattr(self.request, 'retries', 0) if hasattr(self, 'request') else 0
            countdown = min(120, (2 ** retries) * 10)
            logger.warning(
                "Transient AI provider error for message #%d (%s); retrying in %ds (retry %d/3)...",
                message_id, exc, countdown, retries + 1,
            )
            if hasattr(self, 'retry'):
                raise self.retry(exc=exc, countdown=countdown)
        logger.error("Non-retriable AI provider error for message #%d: %s", message_id, exc)
        return False
    except Exception as exc:
        logger.error("Unexpected error in AI processing task for message #%d: %s", message_id, exc)
        return False


def dispatch_inbound_ai_task(message_id: int, force_sync: bool = False) -> bool:
    """
    Dispatches inbound message processing to Celery background queue.
    Falls back to synchronous execution in development, when force_sync=True,
    or when the Celery broker is unreachable.
    """
    queue_backend = getattr(settings, 'WEBHOOK_QUEUE_BACKEND', 'celery').lower()

    if not force_sync and queue_backend != 'sync' and CELERY_AVAILABLE:
        try:
            process_inbound_ai_task.delay(message_id)
            return True
        except Exception as exc:
            logger.warning(
                "Failed to queue AI processing task for msg #%d via Celery (%s); running synchronously.",
                message_id, exc,
            )

    # Synchronous dev fallback
    try:
        process_inbound_ai_task(message_id)
        return True
    except Exception as exc:
        logger.warning("Synchronous AI processing failed for msg #%d: %s", message_id, exc)
        return False
