"""
Facebook Messenger Service.

Handles inbound messaging webhook events (entry[].messaging[]) and outbound
message dispatch for connected Facebook Pages via the official Messenger Platform API.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)

MESSENGER_SESSION_WINDOW_HOURS = 24


class MessengerService:
    """Processes inbound Facebook Messenger messages and dispatches outbound replies."""

    @classmethod
    @transaction.atomic
    def process_inbound_messaging_event(
        cls,
        messaging_event: dict[str, Any],
        page_id: str,
    ) -> Optional[Message]:
        """
        Parses a single messaging event from a Facebook Page webhook payload.
        Resolves or creates Contact and Conversation, and records the inbound Message.
        """
        sender_info = messaging_event.get('sender', {})
        recipient_info = messaging_event.get('recipient', {})
        psid = str(sender_info.get('id', '')).strip()

        # Ignore echo messages (messages sent by the page itself)
        message_data = messaging_event.get('message', {})
        if message_data.get('is_echo'):
            logger.debug("Skipping Messenger echo message.")
            return None

        if not psid:
            logger.warning("Inbound Messenger event missing sender PSID.")
            return None

        # Look up ChannelConnection by Page ID
        channel_conn = ChannelConnection.objects.filter(
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
            external_account_id=page_id,
            status=ChannelConnection.Status.CONNECTED,
        ).select_related('business').first()

        if not channel_conn:
            logger.warning("No active ChannelConnection found for Facebook Page ID %s.", page_id)
            return None

        business = channel_conn.business
        mid = message_data.get('mid', '')

        # Deduplication by external_message_id
        if mid and Message.objects.filter(external_message_id=mid, business=business).exists():
            logger.debug("Duplicate Messenger message %s — skipping.", mid)
            return None

        # Extract message content & type
        text_content = message_data.get('text', '')
        attachments = message_data.get('attachments', [])
        message_type = Message.MessageType.TEXT

        media_url = ''
        if attachments:
            att = attachments[0]
            att_type = att.get('type', '').lower()
            if att_type in ('image', 'audio', 'video', 'file'):
                media_url = att.get('payload', {}).get('url', '')
                if att_type == 'image':
                    message_type = Message.MessageType.IMAGE
                elif att_type == 'audio':
                    message_type = Message.MessageType.AUDIO
                elif att_type == 'video':
                    message_type = Message.MessageType.VIDEO
                else:
                    message_type = Message.MessageType.DOCUMENT

        # Find or create Contact
        contact = cls._resolve_or_create_contact(business, psid, channel_conn)

        # Find or create Conversation
        conversation, _ = Conversation.objects.get_or_create(
            business=business,
            channel_connection=channel_conn,
            contact=contact,
            defaults={
                'channel_type': ChannelConnection.ChannelType.FACEBOOK,
                'status': Conversation.Status.OPEN,
            },
        )

        # Inspect and record Click-to-Messenger ad referral metadata if supplied by Meta
        referral_data = (
            messaging_event.get('referral') or
            messaging_event.get('postback', {}).get('referral') or
            message_data.get('referral')
        )
        if referral_data:
            ref_source = str(referral_data.get('source', '')).strip()
            ad_id = str(referral_data.get('ad_id', '')).strip()
            ads_context = referral_data.get('ads_context_data', {})
            ref_code = str(referral_data.get('ref', '')).strip()
            ref_type = str(referral_data.get('type', '')).strip()
            is_ad_referral = (ref_source.upper() == 'ADS') or bool(ad_id)

            window_hours = getattr(settings, 'MESSENGER_AD_REFERRAL_WINDOW_HOURS', 168) if is_ad_referral else 24
            conversation.metadata['referral'] = {
                'source': ref_source,
                'is_ad_referral': is_ad_referral,
                'ad_id': ad_id,
                'ad_title': ads_context.get('ad_title', ''),
                'ref': ref_code,
                'type': ref_type,
                'photo_url': ads_context.get('photo_url', ''),
                'video_url': ads_context.get('video_url', ''),
                'detected_at': timezone.now().isoformat(),
                'window_type': 'AD_REFERRAL_EXTENDED' if is_ad_referral else 'STANDARD_24H',
                'window_hours': window_hours,
            }
            conversation.save(update_fields=['metadata'])
            logger.info(
                "Recorded Messenger referral metadata for conv #%d (source: %s, ad_id: %s, window: %dh).",
                conversation.pk, ref_source, ad_id, window_hours,
            )

        # Create Message
        msg = Message.objects.create(
            business=business,
            conversation=conversation,
            external_message_id=mid or None,
            sender_type=Message.SenderType.CONTACT,
            sender_contact=contact,
            direction=Message.Direction.INBOUND,
            message_type=message_type,
            text_content=text_content,
            media_url=media_url,
            delivery_status=Message.DeliveryStatus.RECEIVED,
            raw_payload=messaging_event,
        )

        # Update Conversation snapshot
        preview = text_content[:252] + '...' if len(text_content) > 255 else text_content
        if not preview and media_url:
            preview = f"[{message_type}]"

        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview or '[Facebook Message]',
            unread_count=conversation.unread_count + 1,
            status=Conversation.Status.OPEN,
        )

        logger.info("Messenger inbound message #%d created for conversation #%d (PSID %s).", msg.pk, conversation.pk, psid)
        try:
            from apps.ai_assistant.tasks import dispatch_inbound_ai_task
            dispatch_inbound_ai_task(msg.pk)
        except Exception as exc:
            logger.warning("AI processing hook error for Messenger message #%d: %s", msg.pk, exc)

        return msg

    @classmethod
    def _resolve_or_create_contact(cls, business, psid: str, channel_conn: ChannelConnection) -> Contact:
        """
        Locates or creates a Contact for the given PSID.
        Attempts to resolve the user's name via the Page User Profile API if permitted.
        """
        # Look for contact by tags/notes containing PSID or full_name matching PSID
        psid_tag = f"psid:{psid}"
        contact = Contact.objects.filter(
            business=business,
            source=Contact.Source.FACEBOOK,
            notes__contains=psid_tag,
        ).first()

        if contact:
            return contact

        # Attempt to retrieve public name from Graph API
        full_name = f"Facebook User {psid[-4:]}"
        profile_pic = ''
        page_token = channel_conn.get_access_token()
        if page_token:
            try:
                client = MetaBaseClient(access_token=page_token)
                profile = client.request('GET', psid, params={'fields': 'first_name,last_name,profile_pic'})
                first = profile.get('first_name', '')
                last = profile.get('last_name', '')
                if first or last:
                    full_name = f"{first} {last}".strip()
                profile_pic = profile.get('profile_pic', '')
            except Exception:
                pass  # Use fallback name

        contact = Contact.objects.create(
            business=business,
            full_name=full_name,
            source=Contact.Source.FACEBOOK,
            status=Contact.Status.NEW,
            notes=f"Facebook Messenger Contact\n{psid_tag}",
        )
        return contact

    @classmethod
    def check_messaging_eligibility(
        cls,
        conversation: Conversation,
    ) -> tuple[bool, str, str, Optional[timezone.datetime]]:
        """
        Evaluates whether an outbound free-form message can be legally dispatched under Meta policies.
        Distinguishes:
        1. Active standard 24-hour customer service window from user's last inbound message.
        2. Active extended ad referral window (Click-to-Messenger: up to 7 days / 168 hours).
        3. Expired window: prohibits sending and provides informative policy guidance.

        Returns:
            (is_eligible: bool, reason: str, window_type: str, expires_at: Optional[datetime])
        """
        last_inbound = Message.objects.filter(
            conversation=conversation,
            direction=Message.Direction.INBOUND,
        ).order_by('-created_at').first()

        if not last_inbound:
            return (
                False,
                "Cannot send message: no customer message has been received in this conversation. "
                "Meta Messenger policy prohibits initiating unsolicited outbound conversations.",
                "NONE",
                None,
            )

        now = timezone.now()
        ref = conversation.metadata.get('referral', {}) if conversation.metadata else {}

        # 1. Documented Exception: Click-to-Messenger Ad Referral Window (up to 7 days / 168h, min 72h)
        if ref.get('is_ad_referral') or ref.get('source', '').upper() == 'ADS' or ref.get('ad_id'):
            window_hours = ref.get('window_hours', getattr(settings, 'MESSENGER_AD_REFERRAL_WINDOW_HOURS', 168))
            ad_window_expires = last_inbound.created_at + timedelta(hours=window_hours)
            if now <= ad_window_expires:
                remaining_hours = int((ad_window_expires - now).total_seconds() // 3600)
                remaining_mins = int(((ad_window_expires - now).total_seconds() % 3600) // 60)
                ad_title = ref.get('ad_title')
                ad_context_str = f" for ad '{ad_title}'" if ad_title else ""
                return (
                    True,
                    f"Eligible: Active Click-to-Messenger ad referral window{ad_context_str} "
                    f"({remaining_hours}h {remaining_mins}m remaining, expires at {ad_window_expires.strftime('%Y-%m-%d %H:%M UTC')}).",
                    "AD_REFERRAL_EXTENDED",
                    ad_window_expires,
                )

        # 2. Standard 24-Hour Customer Care Window
        std_window_expires = last_inbound.created_at + timedelta(hours=MESSENGER_SESSION_WINDOW_HOURS)
        if now <= std_window_expires:
            remaining_mins = int((std_window_expires - now).total_seconds() // 60)
            return (
                True,
                f"Eligible: Active standard 24-hour customer service window "
                f"({remaining_mins} minutes remaining, expires at {std_window_expires.strftime('%Y-%m-%d %H:%M UTC')}).",
                "STANDARD_24H",
                std_window_expires,
            )

        # 3. Window Expired — Explanatory Policy Guidance
        last_time_str = last_inbound.created_at.strftime('%Y-%m-%d %H:%M UTC')
        return (
            False,
            f"Messaging window closed. The customer's last message was received on {last_time_str} (standard 24-hour window expired). "
            "Meta Messenger Platform policy requires the customer to message first before free-form responses can be sent. "
            "(Policy Note: Human Agent or Message Tags like POST_PURCHASE_UPDATE and CONFIRMED_EVENT_UPDATE are strictly limited "
            "to qualifying transactional events and cannot be used as general-purpose messaging bypasses).",
            "EXPIRED",
            std_window_expires,
        )

    @classmethod
    @transaction.atomic
    def send_text_message(
        cls,
        conversation: Conversation,
        text: str,
        sender_user,
        retry_on_timeout: bool = True,
    ) -> Message:
        """
        Dispatches an outbound message to a Facebook Page user via the Messenger API.
        Enforces active channel status, policy-compliant messaging window checks, and records Message.
        """
        conn = conversation.channel_connection
        if not conn or conn.status != ChannelConnection.Status.CONNECTED:
            raise ValueError("Channel connection is not active.")

        # Messaging window eligibility check (Meta Platform Policies)
        is_eligible, reason, window_type, expires_at = cls.check_messaging_eligibility(conversation)
        if not is_eligible:
            raise ValueError(reason)

        # Extract PSID from contact notes or metadata
        contact = conversation.contact
        psid = cls._extract_psid_from_contact(contact)
        if not psid:
            raise ValueError("Could not determine recipient Facebook PSID.")

        # Create QUEUED message record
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

        page_token = conn.get_access_token()
        client = MetaBaseClient(access_token=page_token)

        payload = {
            'recipient': {'id': psid},
            'messaging_type': 'RESPONSE',
            'message': {'text': text},
        }

        try:
            response = client.request(
                'POST',
                f"{conn.external_account_id or 'me'}/messages",
                json_data=payload,
                retry_on_timeout=retry_on_timeout,
            )
            mid = response.get('message_id', '')
            msg.external_message_id = mid or None
            msg.delivery_status = Message.DeliveryStatus.SENT
            msg.sent_at = timezone.now()
            msg.save(update_fields=['external_message_id', 'delivery_status', 'sent_at'])
        except (MetaAPIError, Exception) as exc:
            msg.delivery_status = Message.DeliveryStatus.FAILED
            msg.failed_at = timezone.now()
            msg.error_message = str(exc)
            msg.save(update_fields=['delivery_status', 'failed_at', 'error_message'])
            logger.error("Failed to send Messenger message #%d: %s", msg.pk, exc)
            raise

        # Update conversation preview
        preview = text[:252] + '...' if len(text) > 255 else text
        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview,
        )
        return msg

    @staticmethod
    def _extract_psid_from_contact(contact: Optional[Contact]) -> Optional[str]:
        if not contact:
            return None
        # Extract from notes format "psid:<ID>"
        notes = contact.notes or ''
        for line in notes.splitlines():
            line = line.strip()
            if line.startswith('psid:'):
                return line.split('psid:', 1)[1].strip()
        # Fallback to phone_number or contact name if numeric
        if contact.phone_number and contact.phone_number.isdigit():
            return contact.phone_number
        return None
