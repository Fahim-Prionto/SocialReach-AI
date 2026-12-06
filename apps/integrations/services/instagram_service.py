"""
Instagram Service.

Handles Instagram account connection persistence, inbound direct message processing,
and outbound message dispatch for Instagram Professional Accounts.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Optional

from django.db import transaction
from django.utils import timezone

from apps.businesses.models import Business
from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient
from apps.integrations.subscription_limits import check_channel_limit
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)

INSTAGRAM_SESSION_WINDOW_HOURS = 24


class InstagramService:
    """Manages Instagram ChannelConnection lifecycle and Direct Messaging."""

    @classmethod
    @transaction.atomic
    def connect_account(
        cls,
        business: Business,
        account_id: str,
        username: str,
        access_token: str,
        account_type: str = 'BUSINESS',
        profile_picture_url: str = '',
        auth_method: str = 'FACEBOOK_LOGIN',
        api_host: str = 'https://graph.facebook.com',
    ) -> ChannelConnection:
        """
        Persists an Instagram Professional account as a ChannelConnection
        with encrypted access token and authentication method metadata.
        """
        can_add, limit_msg = check_channel_limit(business, ChannelConnection.ChannelType.INSTAGRAM)
        if not can_add:
            existing = ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.INSTAGRAM,
                external_account_id=account_id,
            ).first()
            if not existing:
                raise ValueError(limit_msg)

        display_name = f"@{username.lstrip('@')}" if username else f"Instagram {account_id}"
        metadata = {
            'username': username,
            'account_type': account_type,
            'profile_picture_url': profile_picture_url,
            'account_id': account_id,
            'auth_method': auth_method,
            'api_host': api_host,
        }

        conn, created = ChannelConnection.objects.get_or_create(
            business=business,
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            external_account_id=account_id,
            defaults={
                'display_name': display_name,
                'status': ChannelConnection.Status.PENDING,
                'metadata': metadata,
            },
        )

        conn.display_name = display_name
        conn.set_access_token(access_token)
        conn.metadata.update(metadata)
        conn.mark_connected()
        conn.save()
        return conn

    @staticmethod
    def verify_connection(conn: ChannelConnection) -> dict[str, Any]:
        """Verify that the Instagram access token is active using the correct API host."""
        token = conn.get_access_token()
        if not token:
            conn.mark_error()
            conn.save(update_fields=['status'])
            return {'success': False, 'error': 'No access token stored.'}

        base_host = conn.api_host
        client = MetaBaseClient(access_token=token, base_host=base_host)
        try:
            target = conn.external_account_id or 'me'
            info = client.request(
                'GET',
                target,
                params={'fields': 'id,username'},
            )
            conn.mark_connected()
            conn.metadata['verification_info'] = info
            conn.save(update_fields=['status', 'last_verified_at', 'metadata'])
            return {'success': True, 'info': info}
        except MetaAPIError as exc:
            conn.mark_error()
            conn.save(update_fields=['status'])
            return {'success': False, 'error': str(exc)}

    @staticmethod
    def disconnect_account(conn: ChannelConnection) -> None:
        """Safely disconnects an Instagram account, preserving history."""
        conn.mark_disconnected()
        conn.save(update_fields=['status', 'updated_at'])
        logger.info("ChannelConnection #%d (Instagram %s) disconnected.", conn.pk, conn.external_account_id)

    @classmethod
    @transaction.atomic
    def process_inbound_messaging_event(
        cls,
        messaging_event: dict[str, Any],
        instagram_account_id: str,
    ) -> Optional[Message]:
        """
        Parses an inbound Instagram DM event and saves Contact, Conversation, and Message.
        """
        sender_info = messaging_event.get('sender', {})
        igsid = str(sender_info.get('id', '')).strip()

        message_data = messaging_event.get('message', {})
        if message_data.get('is_echo'):
            return None

        if not igsid:
            logger.warning("Inbound Instagram event missing sender IGSID.")
            return None

        channel_conn = ChannelConnection.objects.filter(
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            external_account_id=instagram_account_id,
            status=ChannelConnection.Status.CONNECTED,
        ).select_related('business').first()

        if not channel_conn:
            logger.warning("No active ChannelConnection found for Instagram Account ID %s.", instagram_account_id)
            return None

        business = channel_conn.business
        mid = message_data.get('mid', '')

        # Deduplication
        if mid and Message.objects.filter(external_message_id=mid, business=business).exists():
            return None

        text_content = message_data.get('text', '')
        attachments = message_data.get('attachments', [])
        message_type = Message.MessageType.TEXT
        media_url = ''

        if attachments:
            att = attachments[0]
            att_type = att.get('type', '').lower()
            media_url = att.get('payload', {}).get('url', '')
            if att_type == 'image':
                message_type = Message.MessageType.IMAGE
            elif att_type == 'audio':
                message_type = Message.MessageType.AUDIO
            elif att_type == 'video':
                message_type = Message.MessageType.VIDEO
            else:
                message_type = Message.MessageType.DOCUMENT

        contact = cls._resolve_or_create_contact(business, igsid, channel_conn)

        conversation, _ = Conversation.objects.get_or_create(
            business=business,
            channel_connection=channel_conn,
            contact=contact,
            defaults={
                'channel_type': ChannelConnection.ChannelType.INSTAGRAM,
                'status': Conversation.Status.OPEN,
            },
        )

        # Inspect and record Click-to-Direct ad referral metadata if present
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

            window_hours = getattr(settings, 'INSTAGRAM_AD_REFERRAL_WINDOW_HOURS', 168) if is_ad_referral else 24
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
                "Recorded Instagram referral metadata for conv #%d (source: %s, ad_id: %s, window: %dh).",
                conversation.pk, ref_source, ad_id, window_hours,
            )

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

        preview = text_content[:252] + '...' if len(text_content) > 255 else text_content
        if not preview and media_url:
            preview = f"[{message_type}]"

        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview or '[Instagram Message]',
            unread_count=conversation.unread_count + 1,
            status=Conversation.Status.OPEN,
        )

        logger.info("Instagram inbound message #%d created for conv #%d (IGSID %s).", msg.pk, conversation.pk, igsid)
        try:
            from apps.ai_assistant.tasks import dispatch_inbound_ai_task
            dispatch_inbound_ai_task(msg.pk)
        except Exception as exc:
            logger.warning("AI processing hook error for Instagram message #%d: %s", msg.pk, exc)

        return msg

    @classmethod
    def _resolve_or_create_contact(cls, business, igsid: str, channel_conn: ChannelConnection) -> Contact:
        igsid_tag = f"igsid:{igsid}"
        contact = Contact.objects.filter(
            business=business,
            source=Contact.Source.INSTAGRAM,
            notes__contains=igsid_tag,
        ).first()

        if contact:
            return contact

        full_name = f"Instagram User {igsid[-4:]}"
        token = channel_conn.get_access_token()
        if token:
            try:
                # Use the correct API host for this connection (Instagram Login → graph.instagram.com)
                client = MetaBaseClient(access_token=token, base_host=channel_conn.api_host)
                profile = client.request('GET', igsid, params={'fields': 'name,username,profile_pic'})
                name = profile.get('name') or profile.get('username')
                if name:
                    full_name = f"@{profile.get('username')}" if profile.get('username') else name
            except Exception:
                pass

        contact = Contact.objects.create(
            business=business,
            full_name=full_name,
            source=Contact.Source.INSTAGRAM,
            status=Contact.Status.NEW,
            notes=f"Instagram Direct Message Contact\n{igsid_tag}",
        )
        return contact

    @classmethod
    def check_messaging_eligibility(
        cls,
        conversation: Conversation,
    ) -> tuple[bool, str, str, Optional[timezone.datetime]]:
        """
        Evaluates whether an outbound message can be legally dispatched to an Instagram user.
        Distinguishes:
        1. Active standard 24-hour customer service window from user's last inbound message.
        2. Active extended ad referral window (Click-to-Direct: up to 7 days / 168 hours).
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
                "Instagram messaging policy prohibits initiating unsolicited outbound conversations.",
                "NONE",
                None,
            )

        now = timezone.now()
        ref = conversation.metadata.get('referral', {}) if conversation.metadata else {}

        # 1. Click-to-Direct Ad Referral Window (up to 7 days / 168h, min 72h)
        if ref.get('is_ad_referral') or ref.get('source', '').upper() == 'ADS' or ref.get('ad_id'):
            window_hours = ref.get('window_hours', getattr(settings, 'INSTAGRAM_AD_REFERRAL_WINDOW_HOURS', 168))
            ad_window_expires = last_inbound.created_at + timedelta(hours=window_hours)
            if now <= ad_window_expires:
                remaining_hours = int((ad_window_expires - now).total_seconds() // 3600)
                remaining_mins = int(((ad_window_expires - now).total_seconds() % 3600) // 60)
                ad_title = ref.get('ad_title')
                ad_context_str = f" for ad '{ad_title}'" if ad_title else ""
                return (
                    True,
                    f"Eligible: Active Click-to-Direct ad referral window{ad_context_str} "
                    f"({remaining_hours}h {remaining_mins}m remaining, expires at {ad_window_expires.strftime('%Y-%m-%d %H:%M UTC')}).",
                    "AD_REFERRAL_EXTENDED",
                    ad_window_expires,
                )

        # 2. Standard 24-Hour Customer Care Window
        std_window_expires = last_inbound.created_at + timedelta(hours=INSTAGRAM_SESSION_WINDOW_HOURS)
        if now <= std_window_expires:
            remaining_mins = int((std_window_expires - now).total_seconds() // 60)
            return (
                True,
                f"Eligible: Active standard 24-hour customer service window "
                f"({remaining_mins} minutes remaining, expires at {std_window_expires.strftime('%Y-%m-%d %H:%M UTC')}).",
                "STANDARD_24H",
                std_window_expires,
            )

        # 3. Window Expired
        last_time_str = last_inbound.created_at.strftime('%Y-%m-%d %H:%M UTC')
        return (
            False,
            f"Messaging window closed. The customer's last direct message was received on {last_time_str} "
            "(standard 24-hour window expired). Instagram Messaging API policy requires the customer to message first "
            "before free-form direct messages can be sent.",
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
        Dispatches an outbound Instagram direct message reply.
        Enforces messaging window eligibility per Instagram Platform policies and routes to correct API host.
        """
        conn = conversation.channel_connection
        if not conn or conn.status != ChannelConnection.Status.CONNECTED:
            raise ValueError("Channel connection is not active.")

        # Messaging window eligibility check
        is_eligible, reason, window_type, expires_at = cls.check_messaging_eligibility(conversation)
        if not is_eligible:
            raise ValueError(reason)

        contact = conversation.contact
        igsid = cls._extract_igsid_from_contact(contact)
        if not igsid:
            raise ValueError("Could not determine recipient Instagram ID (IGSID).")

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

        token = conn.get_access_token()
        # Route to graph.instagram.com for Instagram Login, or graph.facebook.com for Facebook Login
        client = MetaBaseClient(access_token=token, base_host=conn.api_host)

        payload = {
            'recipient': {'id': igsid},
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
            logger.error("Failed to send Instagram message #%d: %s", msg.pk, exc)
            raise

        preview = text[:252] + '...' if len(text) > 255 else text
        Conversation.objects.filter(pk=conversation.pk).update(
            last_message_at=timezone.now(),
            last_message_preview=preview,
        )
        return msg

    @staticmethod
    def _extract_igsid_from_contact(contact: Optional[Contact]) -> Optional[str]:
        if not contact:
            return None
        notes = contact.notes or ''
        for line in notes.splitlines():
            line = line.strip()
            if line.startswith('igsid:'):
                return line.split('igsid:', 1)[1].strip()
        if contact.phone_number and contact.phone_number.isdigit():
            return contact.phone_number
        return None
