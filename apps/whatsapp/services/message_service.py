"""
WhatsApp inbound message processing service.
Handles contact lookup/creation, conversation deduplication, and message storage.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message
from apps.whatsapp.services.client import WhatsAppAPIError, WhatsAppClient

logger = logging.getLogger(__name__)

# WhatsApp 24-hour messaging window (session window)
SESSION_WINDOW_HOURS = 24


def _normalize_phone(raw: str) -> str:
    """
    Add a leading '+' if missing.
    WhatsApp webhooks typically send numbers without '+', e.g. '15551234567'.
    """
    raw = raw.strip()
    if raw and not raw.startswith('+'):
        return f'+{raw}'
    return raw


class WhatsAppMessageService:
    """
    Processes inbound WhatsApp messages and sends outbound messages.
    All DB operations are wrapped in transactions to prevent partial writes.
    """

    @staticmethod
    @transaction.atomic
    def process_inbound_message(
        message_payload: dict,
        channel_connection: ChannelConnection,
    ) -> Message | None:
        """
        Parse a single WhatsApp message object from the webhook payload,
        then create/update Contact, Conversation, and Message records.

        Returns the created Message or None if it was a duplicate.
        """
        external_message_id = message_payload.get('id', '')
        from_number = _normalize_phone(message_payload.get('from', ''))
        msg_type = message_payload.get('type', 'unknown').upper()
        timestamp_epoch = message_payload.get('timestamp', '')

        if not from_number:
            logger.warning("Inbound message missing 'from' field — skipping.")
            return None

        # ── 1. Deduplication ─────────────────────────────────────────────────
        if external_message_id:
            if Message.objects.filter(
                external_message_id=external_message_id,
                business=channel_connection.business,
            ).exists():
                logger.debug("Duplicate message %s — skipping.", external_message_id)
                return None

        # ── 2. Find or create Contact ─────────────────────────────────────────
        contact, created = Contact.objects.get_or_create(
            business=channel_connection.business,
            phone_number=from_number,
            defaults={
                'full_name': from_number,   # will be updated when profile arrives
                'source': Contact.Source.WHATSAPP,
                'status': Contact.Status.NEW,
            },
        )
        if created:
            logger.info("New contact created from WhatsApp: %s", from_number)

        # ── 3. Find or create Conversation ────────────────────────────────────
        conversation, _ = Conversation.objects.get_or_create(
            business=channel_connection.business,
            channel_connection=channel_connection,
            contact=contact,
            defaults={
                'channel_type': ChannelConnection.ChannelType.WHATSAPP,
                'status': Conversation.Status.OPEN,
            },
        )

        # ── 4. Extract text content ───────────────────────────────────────────
        text_content = ''
        message_type = Message.MessageType.UNKNOWN
        if msg_type == 'TEXT':
            text_content = message_payload.get('text', {}).get('body', '')
            message_type = Message.MessageType.TEXT
        elif msg_type in ('IMAGE', 'DOCUMENT', 'AUDIO', 'VIDEO', 'STICKER'):
            message_type = getattr(Message.MessageType, msg_type, Message.MessageType.UNKNOWN)
            text_content = message_payload.get(msg_type.lower(), {}).get('caption', '')
        elif msg_type == 'LOCATION':
            message_type = Message.MessageType.LOCATION
            loc = message_payload.get('location', {})
            text_content = f"📍 {loc.get('latitude')}, {loc.get('longitude')}"
        elif msg_type == 'INTERACTIVE':
            message_type = Message.MessageType.INTERACTIVE
            interactive = message_payload.get('interactive', {})
            if interactive.get('type') == 'button_reply':
                text_content = interactive.get('button_reply', {}).get('title', '')
            elif interactive.get('type') == 'list_reply':
                text_content = interactive.get('list_reply', {}).get('title', '')

        # ── 5. Create Message ─────────────────────────────────────────────────
        msg = Message.objects.create(
            business=channel_connection.business,
            conversation=conversation,
            external_message_id=external_message_id or None,
            sender_type=Message.SenderType.CONTACT,
            sender_contact=contact,
            direction=Message.Direction.INBOUND,
            message_type=message_type,
            text_content=text_content,
            delivery_status=Message.DeliveryStatus.RECEIVED,
            raw_payload=message_payload,
        )

        # ── 6. Update Conversation snapshot ───────────────────────────────────
        preview = text_content[:252] + '...' if len(text_content) > 255 else text_content
        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview or f'[{message_type}]',
            unread_count=conversation.unread_count + 1,
            status=Conversation.Status.OPEN,
        )

        logger.info(
            "Inbound message #%d saved (conv #%d, contact %s).",
            msg.pk, conversation.pk, from_number,
        )
        try:
            from apps.ai_assistant.tasks import dispatch_inbound_ai_task
            dispatch_inbound_ai_task(msg.pk)
        except Exception as exc:
            logger.warning("AI processing hook error for WhatsApp message #%d: %s", msg.pk, exc)

        return msg

    @staticmethod
    @transaction.atomic
    def send_text_message(
        conversation: Conversation,
        text: str,
        sender_user,
        retry_on_timeout: bool = True,
    ) -> Message:
        """
        Send a text message on behalf of a team member.
        Creates a Message record first (QUEUED), then calls the API.
        """
        conn = conversation.channel_connection
        if not conn or conn.status != ChannelConnection.Status.CONNECTED:
            raise ValueError("Channel connection is not active.")

        # ── 24-hour session window check ─────────────────────────────────────
        window_start = timezone.now() - timedelta(hours=SESSION_WINDOW_HOURS)
        last_inbound = (
            Message.objects
            .filter(
                conversation=conversation,
                direction=Message.Direction.INBOUND,
                created_at__gte=window_start,
            )
            .order_by('-created_at')
            .first()
        )
        if not last_inbound:
            raise ValueError(
                "Cannot send message: no inbound message within the last 24 hours. "
                "Use a template message to restart the conversation."
            )

        # ── Create QUEUED message record ─────────────────────────────────────
        contact = conversation.contact
        to_number = contact.phone_number.lstrip('+') if contact and contact.phone_number else ''
        if not to_number:
            raise ValueError("Contact has no phone number on record.")

        msg = Message.objects.create(
            business=conversation.business,
            conversation=conversation,
            sender_type=Message.SenderType.TEAM_MEMBER if sender_user else Message.SenderType.SYSTEM,
            sender_user=sender_user,
            direction=Message.Direction.OUTBOUND,
            message_type=Message.MessageType.TEXT,
            text_content=text,
            delivery_status=Message.DeliveryStatus.QUEUED,
        )

        # ── Call the Meta API ─────────────────────────────────────────────────
        try:
            client = WhatsAppClient(
                access_token=conn.get_access_token(),
                phone_number_id=conn.external_phone_number_id,
            )
            response = client.send_text_message(to=to_number, text=text, retry_on_timeout=retry_on_timeout)
            external_id = response.get('messages', [{}])[0].get('id', '')
            msg.external_message_id = external_id or None
            msg.delivery_status = Message.DeliveryStatus.SENT
            msg.sent_at = timezone.now()
            msg.save(update_fields=['external_message_id', 'delivery_status', 'sent_at'])

        except (WhatsAppAPIError, Exception) as exc:
            msg.delivery_status = Message.DeliveryStatus.FAILED
            msg.failed_at = timezone.now()
            msg.error_message = str(exc)
            msg.save(update_fields=['delivery_status', 'failed_at', 'error_message'])
            logger.error("Failed to send WhatsApp message #%d: %s", msg.pk, type(exc).__name__)
            raise

        # ── Update conversation snapshot ──────────────────────────────────────
        preview = text[:252] + '...' if len(text) > 255 else text
        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview,
        )

        return msg

    @staticmethod
    def send_template_message(
        conversation: Conversation,
        template_name: str,
        language_code: str = 'en',
        components: list | None = None,
        sender_user=None,
        rendered_text: str = '',
        retry_on_timeout: bool = False,
    ) -> Message:
        """
        Send a Meta-approved WhatsApp template message (permitted outside the 24h window).
        Does NOT hold a database transaction across the external HTTP call.
        """
        conn = conversation.channel_connection
        if not conn or conn.status != ChannelConnection.Status.CONNECTED:
            raise ValueError("Channel connection is not active.")
        if not template_name:
            raise ValueError("An approved WhatsApp template name is required.")

        contact = conversation.contact
        to_number = contact.phone_number.lstrip('+') if contact and contact.phone_number else ''
        if not to_number:
            raise ValueError("Contact has no phone number on record.")

        msg = Message.objects.create(
            business=conversation.business,
            conversation=conversation,
            sender_type=Message.SenderType.TEAM_MEMBER if sender_user else Message.SenderType.SYSTEM,
            sender_user=sender_user,
            direction=Message.Direction.OUTBOUND,
            message_type=Message.MessageType.TEMPLATE,
            text_content=rendered_text or f"[Template: {template_name}]",
            delivery_status=Message.DeliveryStatus.QUEUED,
        )

        try:
            client = WhatsAppClient(
                access_token=conn.get_access_token(),
                phone_number_id=conn.external_phone_number_id,
            )
            response = client.send_template_message(
                to=to_number,
                template_name=template_name,
                language_code=language_code or 'en',
                components=components,
                retry_on_timeout=retry_on_timeout,
            )
            external_id = response.get('messages', [{}])[0].get('id', '')
            msg.external_message_id = external_id or None
            msg.delivery_status = Message.DeliveryStatus.SENT
            msg.sent_at = timezone.now()
            msg.save(update_fields=['external_message_id', 'delivery_status', 'sent_at'])
        except (WhatsAppAPIError, Exception) as exc:
            msg.delivery_status = Message.DeliveryStatus.FAILED
            msg.failed_at = timezone.now()
            msg.error_message = str(exc)
            msg.save(update_fields=['delivery_status', 'failed_at', 'error_message'])
            logger.error("Failed to send WhatsApp template message #%d: %s", msg.pk, type(exc).__name__)
            raise

        preview_src = rendered_text or f"[Template: {template_name}]"
        preview = preview_src[:252] + '...' if len(preview_src) > 255 else preview_src
        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview,
        )
        return msg
