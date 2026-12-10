"""
Facebook Page Service.

Handles Page connection persistence, webhook subscription, status re-verification,
and account disconnection for Facebook Pages and Messenger channels.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from django.db import transaction
from django.utils import timezone

from apps.businesses.models import Business
from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient
from apps.integrations.subscription_limits import check_channel_limit

logger = logging.getLogger(__name__)


class FacebookPageService:
    """Manages Facebook Page ChannelConnection lifecycle."""

    @classmethod
    @transaction.atomic
    def connect_page(
        cls,
        business: Business,
        page_id: str,
        page_name: str,
        page_access_token: str,
        category: str = '',
        picture_url: str = '',
        tasks: Optional[list[str]] = None,
        scopes: Optional[list[str]] = None,
    ) -> ChannelConnection:
        """
        Persists a Facebook Page as a ChannelConnection with encrypted Page Access Token
        and subscribes the Page to webhook events.
        """
        # Verify subscription limits
        can_add, limit_msg = check_channel_limit(business, ChannelConnection.ChannelType.FACEBOOK)
        if not can_add:
            # Check if updating an existing connection (doesn't count towards new)
            existing = ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
                external_account_id=page_id,
            ).first()
            if not existing:
                raise ValueError(limit_msg)

        metadata = {
            'category': category,
            'picture_url': picture_url,
            'tasks': tasks or [],
            'page_id': page_id,
        }
        if scopes:
            metadata['scopes'] = scopes

        conn, created = ChannelConnection.objects.get_or_create(
            business=business,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
            external_account_id=page_id,
            defaults={
                'display_name': page_name,
                'status': ChannelConnection.Status.PENDING,
                'metadata': metadata,
            },
        )

        conn.display_name = page_name
        conn.set_access_token(page_access_token)
        conn.metadata.update(metadata)
        conn.save()

        # Subscribe page to webhooks for Messenger
        sub_success, sub_error = cls.subscribe_page_to_webhooks(page_id, page_access_token)
        if sub_success:
            conn.mark_connected()
        else:
            conn.mark_error()
            conn.metadata['last_subscription_error'] = sub_error

        conn.save()
        return conn

    @classmethod
    def connect_page_from_token(
        cls,
        business: Business,
        raw_token: str,
        page_id: str = '',
        display_name: str = '',
    ) -> ChannelConnection:
        """
        Verify a manually supplied Page Access Token (or User/System User token)
        against Meta Graph API, resolve Page ID/name/metadata automatically, and
        persist + subscribe the Page connection.
        """
        token = (raw_token or '').strip()
        target_page_id = (page_id or '').strip()
        if not token:
            raise ValueError("A Facebook Page Access Token is required.")

        client = MetaBaseClient(access_token=token)
        resolved_token = token
        page_info: dict[str, Any] = {}

        if target_page_id:
            # First check if token is a User/System User token that exposes the Page's own token via /me/accounts
            try:
                accounts_resp = client.request(
                    'GET',
                    'me/accounts',
                    params={'fields': 'id,name,category,access_token,picture{url},tasks', 'limit': 50},
                )
                for p in (accounts_resp.get('data', []) or []):
                    if str(p.get('id', '')) == target_page_id:
                        page_info = p
                        if p.get('access_token'):
                            resolved_token = p['access_token']
                        break
            except MetaAPIError:
                pass

            if not page_info:
                page_info = client.request(
                    'GET',
                    target_page_id,
                    params={'fields': 'id,name,category,picture{url}'},
                )
        else:
            me_info = client.request(
                'GET',
                'me',
                params={'fields': 'id,name,category,picture{url}'},
            )
            if me_info.get('category'):
                page_info = me_info
            else:
                # Likely a User/System User token; inspect /me/accounts to extract the Page token
                accounts_resp = client.request(
                    'GET',
                    'me/accounts',
                    params={'fields': 'id,name,category,access_token,picture{url},tasks', 'limit': 25},
                )
                pages = accounts_resp.get('data', []) or []
                if len(pages) == 1:
                    page_info = pages[0]
                    if page_info.get('access_token'):
                        resolved_token = page_info['access_token']
                elif len(pages) > 1:
                    names = ', '.join(f"{p.get('name', 'Page')} ({p.get('id')})" for p in pages[:5])
                    raise ValueError(
                        f"This token manages multiple Pages ({names}). Please also enter the target Page ID."
                    )
                else:
                    page_info = me_info

        resolved_id = str(page_info.get('id') or target_page_id).strip()
        if not resolved_id:
            raise ValueError("Could not determine Facebook Page ID from the supplied token.")

        resolved_name = (display_name or '').strip() or page_info.get('name') or f"Facebook Page {resolved_id}"
        picture_url = page_info.get('picture', {}).get('data', {}).get('url', '')

        return cls.connect_page(
            business=business,
            page_id=resolved_id,
            page_name=resolved_name,
            page_access_token=resolved_token,
            category=page_info.get('category', ''),
            picture_url=picture_url,
            tasks=page_info.get('tasks', []),
            scopes=['manual_page_token'],
        )

    @staticmethod
    def subscribe_page_to_webhooks(page_id: str, page_access_token: str) -> tuple[bool, str]:
        """
        Subscribes the Page to the app's webhook fields for Messenger.
        Calls POST /{page_id}/subscribed_apps with subscribed_fields.
        """
        client = MetaBaseClient(access_token=page_access_token)
        try:
            response = client.request(
                'POST',
                f"{page_id}/subscribed_apps",
                params={
                    'subscribed_fields': 'messages,messaging_postbacks,message_reads,message_deliveries',
                },
            )
            success = response.get('success', False)
            if success:
                logger.info("Facebook Page %s subscribed to webhooks successfully.", page_id)
                return True, ""
            return False, "Page subscription returned success=False."
        except MetaAPIError as exc:
            logger.warning("Failed to subscribe Page %s to webhooks: %s", page_id, exc)
            return False, str(exc)

    @staticmethod
    def verify_connection(conn: ChannelConnection) -> dict[str, Any]:
        """
        Verify that the Page access token is still active and valid.
        """
        page_token = conn.get_access_token()
        if not page_token:
            conn.mark_error()
            conn.save(update_fields=['status'])
            return {'success': False, 'error': 'No access token stored.'}

        client = MetaBaseClient(access_token=page_token)
        try:
            info = client.request(
                'GET',
                conn.external_account_id or 'me',
                params={'fields': 'id,name,is_published,category'},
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
    def disconnect_page(conn: ChannelConnection) -> None:
        """
        Safely disconnects a Facebook Page.
        Preserves all existing conversations, messages, and contact records.
        """
        conn.mark_disconnected()
        conn.save(update_fields=['status', 'updated_at'])
        logger.info("ChannelConnection #%d (FB Page %s) disconnected.", conn.pk, conn.external_account_id)

    @classmethod
    def sync_page_conversations(
        cls,
        conn: ChannelConnection,
        limit: int = 20,
        retry_unreplied: bool = False,
    ) -> dict[str, int]:
        """
        Pull recent Messenger conversations and messages for a connected Facebook
        Page via Meta Graph API (``/{page_id}/conversations``) into the tenant schema.
        Triggers AI processing synchronously for any recent unreplied inbound message.
        """
        from datetime import timedelta
        from django.utils.dateparse import parse_datetime
        from apps.ai_assistant.models import AIConversationState, AIMessageAnalysis, BusinessAISettings
        from apps.ai_assistant.tasks import dispatch_inbound_ai_task
        from apps.businesses.schema_manager import tenant_schema_context
        from apps.contacts.models import Contact
        from apps.unified_inbox.models import Conversation, Message

        page_token = conn.get_access_token()
        page_id = str(conn.external_account_id or '').strip()
        if not page_token or not page_id:
            raise ValueError("Missing Facebook Page ID or access token.")

        client = MetaBaseClient(access_token=page_token)
        resp = client.request(
            'GET',
            f"{page_id}/conversations",
            params={
                'fields': 'id,updated_time,participants,messages.limit(20){id,message,from,to,created_time,attachments}',
                'limit': limit,
            },
        )
        raw_convs = resp.get('data', []) or []

        synced_convs = 0
        synced_msgs = 0
        ai_triggered = 0

        with tenant_schema_context(conn.business):
            ai_settings = BusinessAISettings.get_for_business(conn.business)
            for conv_data in raw_convs:
                participants = (conv_data.get('participants') or {}).get('data', []) or []
                customer = next((p for p in participants if str(p.get('id', '')) != page_id), None)
                if not customer:
                    continue

                psid = str(customer.get('id', '')).strip()
                if not psid:
                    continue
                customer_name = (customer.get('name') or '').strip()

                psid_tag = f"psid:{psid}"
                contact = Contact.objects.filter(
                    business=conn.business,
                    source=Contact.Source.FACEBOOK,
                    notes__contains=psid_tag,
                ).first()

                if not contact:
                    contact = Contact.objects.create(
                        business=conn.business,
                        full_name=customer_name or f"Facebook User {psid[-4:]}",
                        source=Contact.Source.FACEBOOK,
                        status=Contact.Status.NEW,
                        notes=f"Facebook Messenger Contact\n{psid_tag}",
                    )
                elif customer_name and contact.full_name.startswith("Facebook User "):
                    contact.full_name = customer_name
                    contact.save(update_fields=['full_name', 'updated_at'])

                conv, conv_created = Conversation.objects.get_or_create(
                    business=conn.business,
                    channel_connection=conn,
                    contact=contact,
                    defaults={
                        'channel_type': ChannelConnection.ChannelType.FACEBOOK,
                        'status': Conversation.Status.OPEN,
                    },
                )
                if conv_created:
                    synced_convs += 1

                raw_msgs = list(reversed((conv_data.get('messages') or {}).get('data', []) or []))
                latest_dt = conv.last_message_at
                latest_preview = conv.last_message_preview
                new_inbound = 0

                for m in raw_msgs:
                    mid = str(m.get('id', '')).strip()
                    if not mid:
                        continue
                    if Message.objects.filter(external_message_id=mid, business=conn.business).exists():
                        continue

                    from_id = str((m.get('from') or {}).get('id', '')).strip()
                    is_outbound = (from_id == page_id)
                    text_content = (m.get('message') or '').strip()

                    media_url = ''
                    msg_type = Message.MessageType.TEXT
                    attachments = (m.get('attachments') or {}).get('data', []) or []
                    if attachments:
                        att = attachments[0]
                        if att.get('image_data', {}).get('url'):
                            media_url = att['image_data']['url']
                            msg_type = Message.MessageType.IMAGE
                        elif att.get('video_data', {}).get('url'):
                            media_url = att['video_data']['url']
                            msg_type = Message.MessageType.VIDEO
                        elif att.get('file_url'):
                            media_url = att['file_url']
                            msg_type = Message.MessageType.DOCUMENT

                    if not text_content and not media_url:
                        continue

                    msg_dt = parse_datetime(m.get('created_time', '') or '') or timezone.now()
                    if timezone.is_naive(msg_dt):
                        msg_dt = timezone.make_aware(msg_dt)
                    msg = Message.objects.create(
                        business=conn.business,
                        conversation=conv,
                        external_message_id=mid,
                        sender_type=Message.SenderType.TEAM_MEMBER if is_outbound else Message.SenderType.CONTACT,
                        sender_contact=None if is_outbound else contact,
                        direction=Message.Direction.OUTBOUND if is_outbound else Message.Direction.INBOUND,
                        message_type=msg_type,
                        text_content=text_content,
                        media_url=media_url,
                        delivery_status=Message.DeliveryStatus.SENT if is_outbound else Message.DeliveryStatus.RECEIVED,
                        raw_payload=m,
                    )
                    Message.objects.filter(pk=msg.pk).update(created_at=msg_dt)
                    synced_msgs += 1
                    if not is_outbound:
                        new_inbound += 1

                    if latest_dt is None or msg_dt >= latest_dt:
                        latest_dt = msg_dt
                        latest_preview = (text_content[:252] + '...') if len(text_content) > 255 else (text_content or f"[{msg_type}]")

                if new_inbound > 0 or (latest_dt and latest_dt != conv.last_message_at):
                    update_data: dict[str, Any] = {
                        'last_message_at': latest_dt or timezone.now(),
                        'last_message_preview': latest_preview or '[Facebook Message]',
                    }
                    if new_inbound > 0:
                        update_data['unread_count'] = conv.unread_count + new_inbound
                        update_data['status'] = Conversation.Status.OPEN
                    Conversation.objects.filter(pk=conv.pk).update(**update_data)

                # Evaluate latest message in thread for AI processing / auto-reply
                latest_msg = (
                    Message.objects.filter(conversation=conv)
                    .order_by('-created_at', '-id')
                    .first()
                )
                if (
                    latest_msg
                    and latest_msg.direction == Message.Direction.INBOUND
                    and latest_msg.text_content
                    and ai_settings.is_enabled
                    and (timezone.now() - latest_msg.created_at) < timedelta(hours=24)
                ):
                    existing_ai = AIMessageAnalysis.objects.filter(message=latest_msg).first()
                    if existing_ai and retry_unreplied and ai_settings.auto_reply_enabled and not existing_ai.auto_replied and not existing_ai.requires_handover:
                        ai_state = AIConversationState.objects.filter(conversation=conv).first()
                        if not ai_state or ai_state.mode == AIConversationState.ControlMode.AI_ACTIVE:
                            existing_ai.delete()
                            existing_ai = None

                    if existing_ai is None:
                        try:
                            dispatch_inbound_ai_task(latest_msg.pk, force_sync=True)
                            ai_triggered += 1
                        except Exception as ai_exc:
                            logger.warning("AI hook skipped for synced Messenger msg #%d: %s", latest_msg.pk, ai_exc)

        return {
            'conversations_created': synced_convs,
            'messages_synced': synced_msgs,
            'ai_triggered': ai_triggered,
        }
