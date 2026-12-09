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
