"""
WhatsApp webhook views.

GET  /webhooks/whatsapp/  — Meta webhook verification challenge
POST /webhooks/whatsapp/  — Inbound messages and status updates
"""
from __future__ import annotations

import hashlib
import json
import logging

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.unified_inbox.models import WebhookEvent
from apps.whatsapp.services.webhook_service import (
    WhatsAppWebhookService,
    validate_signature,
)

logger = logging.getLogger(__name__)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def whatsapp_webhook(request: HttpRequest) -> HttpResponse:
    """Single endpoint that handles both Meta's verification challenge and live events."""

    # ── GET: Meta webhook verification ───────────────────────────────────────
    if request.method == 'GET':
        mode = request.GET.get('hub.mode', '')
        token = request.GET.get('hub.verify_token', '')
        challenge = request.GET.get('hub.challenge', '')

        expected_token = settings.META_WEBHOOK_VERIFY_TOKEN
        if mode == 'subscribe' and expected_token and token == expected_token:
            logger.info("WhatsApp webhook verified successfully.")
            return HttpResponse(challenge, content_type='text/plain', status=200)

        logger.warning("Webhook verification failed — invalid token or mode.")
        return HttpResponse('Forbidden', status=403)

    # ── POST: Inbound webhook event ───────────────────────────────────────────
    raw_body = request.body
    signature = request.headers.get('X-Hub-Signature-256', '')

    app_secret = settings.META_APP_SECRET
    if app_secret and not validate_signature(raw_body, signature, app_secret):
        logger.warning("WhatsApp webhook signature validation failed.")
        return HttpResponse('Forbidden', status=403)

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, ValueError):
        logger.warning("WhatsApp webhook received invalid JSON body.")
        return HttpResponse('Bad Request', status=400)

    if payload.get('object') != 'whatsapp_business_account':
        return HttpResponse('OK', status=200)

    dedup_key = hashlib.sha256(raw_body).hexdigest()
    event, created = WebhookEvent.objects.get_or_create(
        dedup_key=dedup_key,
        defaults={
            'provider': 'whatsapp',
            'payload': payload,
            'processing_status': WebhookEvent.Status.RECEIVED,
        },
    )

    if not created:
        logger.debug("Duplicate WhatsApp webhook event (dedup_key=%s) — ignored.", dedup_key[:16])
        return HttpResponse('OK', status=200)

    try:
        from apps.integrations.tasks import dispatch_whatsapp_webhook_event
        dispatch_whatsapp_webhook_event(event.pk)
    except Exception as exc:
        logger.error("Webhook processing error (event #%d): %s", event.pk, type(exc).__name__)

    return HttpResponse('OK', status=200)
