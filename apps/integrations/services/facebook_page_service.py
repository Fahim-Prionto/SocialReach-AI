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
