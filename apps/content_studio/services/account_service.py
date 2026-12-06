"""
Social Account Capability & Permission Validation Service.
Reuses existing ChannelConnection records from apps.integrations without duplicating connections.
Evaluates granular health states and verifies Meta publishing permissions independently
from messaging permissions before display, scheduling, or dispatch.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from django.utils import timezone

from apps.content_studio.models import ContentStudioSettings, SocialPostTarget
from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient

logger = logging.getLogger(__name__)

FACEBOOK_PUBLISH_TASKS = {'CREATE_CONTENT', 'MANAGE'}
FACEBOOK_PUBLISH_SCOPES = {'pages_manage_posts'}
INSTAGRAM_PUBLISH_SCOPES = {'instagram_business_content_publish', 'instagram_content_publish'}


@dataclass
class AccountPublishingCapability:
    connection: ChannelConnection
    platform: str
    can_publish: bool
    permission_status: str  # READY, MISSING_PERMISSIONS, ACCOUNT_UNSUPPORTED, DISCONNECTED, TOKEN_MISSING
    health_status: str = 'CONNECTED'  # CONNECTED, REAUTHORIZATION_REQUIRED, PERMISSION_MISSING, DISCONNECTED, ACCOUNT_UNAVAILABLE, PUBLISHING_SUSPENDED
    missing_permissions: List[str] = field(default_factory=list)
    supported_formats: List[str] = field(default_factory=list)
    reason: str = ''
    profile_image: str = ''
    username_or_name: str = ''
    account_type: str = ''
    last_published_post: Optional[SocialPostTarget] = None
    quota_info: Dict[str, Any] = field(default_factory=dict)


class SocialAccountCapabilityService:
    """Evaluates Meta publishing eligibility independently from messaging authorization."""

    @classmethod
    def get_business_accounts(cls, business) -> List[AccountPublishingCapability]:
        conns = ChannelConnection.objects.filter(
            business=business,
            channel_type__in=[ChannelConnection.ChannelType.FACEBOOK, ChannelConnection.ChannelType.INSTAGRAM],
        ).order_by('-created_at')
        return [cls.evaluate_connection(c) for c in conns]

    @classmethod
    def get_publishable_connections(cls, business):
        """Returns ChannelConnections eligible to appear as active targets in composer/scheduler."""
        return ChannelConnection.objects.filter(
            business=business,
            channel_type__in=[ChannelConnection.ChannelType.FACEBOOK, ChannelConnection.ChannelType.INSTAGRAM],
            status=ChannelConnection.Status.CONNECTED,
        ).order_by('channel_type', 'display_name')

    @staticmethod
    def _is_token_expired(meta: dict) -> bool:
        raw_exp = meta.get('token_expires_at') or meta.get('expires_at')
        if not raw_exp:
            return False
        try:
            dt = datetime.fromisoformat(str(raw_exp).replace('Z', '+00:00'))
            if timezone.is_naive(dt):
                dt = dt.replace(tzinfo=timezone.utc)
            return dt <= timezone.now()
        except Exception:
            return False

    @classmethod
    def evaluate_connection(cls, conn: ChannelConnection) -> AccountPublishingCapability:
        meta = conn.metadata or {}
        platform = conn.channel_type
        last_target = (
            SocialPostTarget.objects.filter(
                business=conn.business,
                channel_connection=conn,
                status=SocialPostTarget.TargetStatus.PUBLISHED,
            )
            .order_by('-published_at')
            .first()
        )
        profile_img = meta.get('picture_url') or meta.get('profile_picture_url') or ''
        quota_info = meta.get('publishing_quota') or {}

        studio_settings = ContentStudioSettings.for_business(conn.business)
        if studio_settings.is_publishing_suspended:
            return AccountPublishingCapability(
                connection=conn,
                platform=platform,
                can_publish=False,
                permission_status='ACCOUNT_UNSUPPORTED',
                health_status='PUBLISHING_SUSPENDED',
                reason=studio_settings.suspension_reason or "Social publishing is suspended by Super Admin.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('account_type', ''),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        if conn.status in (ChannelConnection.Status.DISCONNECTED, ChannelConnection.Status.SUSPENDED, ChannelConnection.Status.PENDING):
            return AccountPublishingCapability(
                connection=conn,
                platform=platform,
                can_publish=False,
                permission_status='DISCONNECTED',
                health_status='DISCONNECTED',
                reason=f"Account status is {conn.status}. Reconnect account before publishing.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('account_type', ''),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        if conn.status == ChannelConnection.Status.ERROR or meta.get('reauth_required') or cls._is_token_expired(meta):
            return AccountPublishingCapability(
                connection=conn,
                platform=platform,
                can_publish=False,
                permission_status='TOKEN_MISSING',
                health_status='REAUTHORIZATION_REQUIRED',
                reason="Access token expired, revoked, or errored. Reauthorize this Meta account.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('account_type', ''),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        if meta.get('account_unavailable'):
            return AccountPublishingCapability(
                connection=conn,
                platform=platform,
                can_publish=False,
                permission_status='ACCOUNT_UNSUPPORTED',
                health_status='ACCOUNT_UNAVAILABLE',
                reason=meta.get('unavailable_reason') or "Account is unpublished, restricted, or unavailable on Meta.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('account_type', ''),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        token = conn.get_access_token()
        if not token:
            return AccountPublishingCapability(
                connection=conn,
                platform=platform,
                can_publish=False,
                permission_status='TOKEN_MISSING',
                health_status='REAUTHORIZATION_REQUIRED',
                reason="Access token is missing or cannot be decrypted. Reauthorize account.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('account_type', ''),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        if platform == ChannelConnection.ChannelType.FACEBOOK:
            return cls._evaluate_facebook(conn, meta, profile_img, last_target, quota_info)
        elif platform == ChannelConnection.ChannelType.INSTAGRAM:
            return cls._evaluate_instagram(conn, meta, profile_img, last_target, quota_info)

        return AccountPublishingCapability(
            connection=conn,
            platform=platform,
            can_publish=False,
            permission_status='ACCOUNT_UNSUPPORTED',
            health_status='ACCOUNT_UNAVAILABLE',
            reason=f"Platform '{platform}' is not supported for Content Studio publishing.",
            profile_image=profile_img,
            username_or_name=conn.display_name,
            last_published_post=last_target,
        )

    @classmethod
    def _evaluate_facebook(
        cls,
        conn: ChannelConnection,
        meta: dict,
        profile_img: str,
        last_target: Optional[SocialPostTarget],
        quota_info: Dict[str, Any],
    ) -> AccountPublishingCapability:
        if meta.get('verification_info', {}).get('is_published') is False:
            return AccountPublishingCapability(
                connection=conn,
                platform='FACEBOOK',
                can_publish=False,
                permission_status='ACCOUNT_UNSUPPORTED',
                health_status='ACCOUNT_UNAVAILABLE',
                reason="Facebook Page is currently unpublished on Meta and cannot receive API posts.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('category', 'Facebook Page'),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        scopes = set(meta.get('scopes') or [])
        tasks = set(meta.get('tasks') or [])
        missing = []

        if not scopes or not (scopes & FACEBOOK_PUBLISH_SCOPES):
            missing.append('pages_manage_posts')

        if tasks and not (tasks & FACEBOOK_PUBLISH_TASKS):
            missing.append('Page task: CREATE_CONTENT or MANAGE')

        if missing:
            return AccountPublishingCapability(
                connection=conn,
                platform='FACEBOOK',
                can_publish=False,
                permission_status='MISSING_PERMISSIONS',
                health_status='PERMISSION_MISSING',
                missing_permissions=missing,
                reason=(
                    "Page is connected for messaging, but Facebook publishing authorization "
                    "(pages_manage_posts) has not been granted. Reauthorize with publishing permissions."
                ),
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=meta.get('category', 'Facebook Page'),
                last_published_post=last_target,
                quota_info=quota_info,
            )

        return AccountPublishingCapability(
            connection=conn,
            platform='FACEBOOK',
            can_publish=True,
            permission_status='READY',
            health_status='CONNECTED',
            supported_formats=['TEXT', 'LINK', 'IMAGE', 'CAROUSEL', 'VIDEO'],
            reason="Authorized for Facebook Page publishing.",
            profile_image=profile_img,
            username_or_name=conn.display_name,
            account_type=meta.get('category', 'Facebook Page'),
            last_published_post=last_target,
            quota_info=quota_info,
        )

    @classmethod
    def _evaluate_instagram(
        cls,
        conn: ChannelConnection,
        meta: dict,
        profile_img: str,
        last_target: Optional[SocialPostTarget],
        quota_info: Dict[str, Any],
    ) -> AccountPublishingCapability:
        account_type = str(meta.get('account_type', 'BUSINESS')).upper()
        if account_type == 'PERSONAL':
            return AccountPublishingCapability(
                connection=conn,
                platform='INSTAGRAM',
                can_publish=False,
                permission_status='ACCOUNT_UNSUPPORTED',
                health_status='ACCOUNT_UNAVAILABLE',
                reason="Personal Instagram accounts cannot publish via Meta APIs. Switch to a Business or Creator account.",
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=account_type,
                last_published_post=last_target,
                quota_info=quota_info,
            )

        scopes = set(meta.get('scopes') or [])
        missing = []
        if not (scopes & INSTAGRAM_PUBLISH_SCOPES):
            needed = 'instagram_business_content_publish' if conn.is_instagram_login else 'instagram_content_publish'
            missing.append(needed)

        if missing:
            return AccountPublishingCapability(
                connection=conn,
                platform='INSTAGRAM',
                can_publish=False,
                permission_status='MISSING_PERMISSIONS',
                health_status='PERMISSION_MISSING',
                missing_permissions=missing,
                reason=(
                    "Instagram account lacks publishing permission. Reauthorize with publishing scopes before scheduling."
                ),
                profile_image=profile_img,
                username_or_name=conn.display_name,
                account_type=account_type,
                last_published_post=last_target,
                quota_info=quota_info,
            )

        return AccountPublishingCapability(
            connection=conn,
            platform='INSTAGRAM',
            can_publish=True,
            permission_status='READY',
            health_status='CONNECTED',
            supported_formats=['IMAGE', 'CAROUSEL', 'VIDEO', 'REEL'],
            reason="Authorized for Instagram Professional publishing (Image, Carousel, Video, Reels).",
            profile_image=profile_img,
            username_or_name=conn.display_name,
            account_type=account_type,
            last_published_post=last_target,
            quota_info=quota_info,
        )

    @classmethod
    def refresh_account_permissions(cls, conn: ChannelConnection) -> Dict[str, Any]:
        """Refreshes account status, granted tasks, and IG quota info live from Meta Graph API."""
        token = conn.get_access_token()
        if not token:
            meta = dict(conn.metadata or {})
            meta['reauth_required'] = True
            conn.metadata = meta
            conn.mark_error()
            conn.save(update_fields=['status', 'metadata'])
            return {'success': False, 'error': 'Access token is missing.'}

        client = MetaBaseClient(access_token=token, base_host=conn.api_host)
        try:
            if conn.channel_type == ChannelConnection.ChannelType.FACEBOOK:
                info = client.request(
                    'GET',
                    conn.external_account_id or 'me',
                    params={'fields': 'id,name,category,picture{url},tasks,is_published'},
                )
                meta = dict(conn.metadata or {})
                meta['reauth_required'] = False
                meta['account_unavailable'] = (info.get('is_published') is False)
                if info.get('tasks'):
                    meta['tasks'] = info['tasks']
                if info.get('picture', {}).get('data', {}).get('url'):
                    meta['picture_url'] = info['picture']['data']['url']
                meta['verification_info'] = info
                conn.metadata = meta
                conn.display_name = info.get('name', conn.display_name)
                conn.mark_connected()
                conn.save(update_fields=['display_name', 'status', 'last_verified_at', 'metadata'])
                return {'success': True, 'info': info}

            elif conn.channel_type == ChannelConnection.ChannelType.INSTAGRAM:
                fields = 'id,username,account_type,profile_picture_url'
                target = conn.external_account_id or 'me'
                info = client.request('GET', target, params={'fields': fields})
                meta = dict(conn.metadata or {})
                meta['reauth_required'] = False
                meta['account_unavailable'] = False
                if info.get('account_type'):
                    meta['account_type'] = info['account_type']
                if info.get('profile_picture_url'):
                    meta['profile_picture_url'] = info['profile_picture_url']
                if info.get('username'):
                    meta['username'] = info['username']
                    conn.display_name = f"@{info['username'].lstrip('@')}"
                meta['verification_info'] = info

                # Query official IG 24-hour publishing limit best-effort
                try:
                    quota = client.request(
                        'GET',
                        f"{target}/content_publishing_limit",
                        params={'fields': 'quota_usage,config'},
                    )
                    if isinstance(quota, dict):
                        data_list = quota.get('data') or [quota]
                        if data_list:
                            meta['publishing_quota'] = data_list[0]
                except MetaAPIError:
                    pass

                conn.metadata = meta
                conn.mark_connected()
                conn.save(update_fields=['display_name', 'status', 'last_verified_at', 'metadata'])
                return {'success': True, 'info': info}

        except MetaAPIError as exc:
            meta = dict(conn.metadata or {})
            if exc.error_code == 190 or exc.status_code == 401:
                meta['reauth_required'] = True
            elif exc.error_code in (25, 2207050):
                meta['account_unavailable'] = True
                meta['unavailable_reason'] = str(exc)
            conn.metadata = meta
            conn.mark_error()
            conn.save(update_fields=['status', 'metadata'])
            return {'success': False, 'error': str(exc)}

        return {'success': False, 'error': 'Unsupported channel type.'}
