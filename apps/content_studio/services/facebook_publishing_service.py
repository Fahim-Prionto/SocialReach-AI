"""
Facebook Page publishing, insights, signed media URL generation, and reconciliation service
via official Meta Graph API v22.0.
Supports TEXT, LINK, single IMAGE, multi-image CAROUSEL (attached_media), and VIDEO.
"""
from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any, Optional

import requests
from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import (
    MetaAPIError,
    MetaAmbiguousTimeoutError,
    MetaBaseClient,
)

logger = logging.getLogger(__name__)

MEDIA_DELIVERY_SALT = 'content-studio-meta-media-v1'
MEDIA_DELIVERY_MAX_AGE_SECONDS = 900  # 15 minutes short-lived scoped URL


def build_signed_media_token(asset_id: int, business_id: int, target_id: int = 0) -> str:
    signer = signing.TimestampSigner(salt=MEDIA_DELIVERY_SALT)
    return signer.sign_object({
        'a': int(asset_id),
        'b': int(business_id),
        't': int(target_id or 0),
    })


def verify_signed_media_token(token: str, max_age: int = MEDIA_DELIVERY_MAX_AGE_SECONDS) -> dict[str, int]:
    signer = signing.TimestampSigner(salt=MEDIA_DELIVERY_SALT)
    return signer.unsign_object(token, max_age=max_age)


def resolve_public_media_url(asset: Any, target: Any = None) -> Optional[str]:
    """
    Returns an HTTPS public URL for a SocialMediaAsset for Meta server fetching.
    Uses a short-lived signed publishing delivery endpoint bound to (asset, business, target)
    rather than exposing permanent MEDIA_URL directory paths.
    """
    if not asset or not getattr(asset, 'stored_file', None):
        return None
    try:
        file_url = asset.stored_file.url
    except Exception:
        return None
    if file_url.startswith('https://'):
        return file_url

    base = (
        getattr(settings, 'CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL', '')
        or getattr(settings, 'SITE_URL', '')
        or ''
    ).strip().rstrip('/')
    if base.startswith('https://') and not any(h in base for h in ('localhost', '127.0.0.1')):
        token = build_signed_media_token(
            asset_id=asset.pk,
            business_id=asset.business_id,
            target_id=getattr(target, 'pk', 0) or 0,
        )
        delivery_path = reverse('content_studio_media_signed_deliver', kwargs={'token': token})
        return f"{base}{delivery_path}"
    return None


class FacebookPublishingService:
    """Publishes approved content targets to connected Facebook Pages."""

    @staticmethod
    def _build_client(connection: ChannelConnection) -> MetaBaseClient:
        token = connection.get_access_token()
        if not token:
            raise MetaAPIError("Missing Facebook Page access token.", status_code=401, error_code=190)
        return MetaBaseClient(access_token=token, base_host=connection.api_host or None)

    @classmethod
    def _post_multipart_file(
        cls,
        client: MetaBaseClient,
        path: str,
        file_path: str,
        data: dict[str, Any],
        mime_type: str = 'application/octet-stream',
    ) -> dict[str, Any]:
        clean_path = path.lstrip('/')
        url = f"{client.base_url}/{clean_path}"
        headers = {'Accept': 'application/json'}
        if client._access_token:
            headers['Authorization'] = f'Bearer {client._access_token}'

        try:
            with open(file_path, 'rb') as fh:
                filename = os.path.basename(file_path)
                response = requests.post(
                    url=url,
                    data=data,
                    files={'source': (filename, fh, mime_type)},
                    headers=headers,
                    timeout=client.timeout,
                )
        except requests.ConnectTimeout as exc:
            raise MetaAPIError(
                f"Connect timeout uploading media to Facebook: {exc}",
                status_code=0,
            ) from exc
        except requests.RequestException as exc:
            raise MetaAmbiguousTimeoutError(
                f"Ambiguous timeout/network error uploading media to Facebook: {exc}",
                status_code=0,
            ) from exc

        if not response.ok:
            try:
                err_obj = response.json().get('error', {})
                msg = err_obj.get('message', response.text)
                code = err_obj.get('code', 0)
                subcode = err_obj.get('error_subcode', 0)
            except ValueError:
                msg = response.text
                code = 0
                subcode = 0
            raise MetaAPIError(
                message=msg,
                status_code=response.status_code,
                error_code=code,
                error_subcode=subcode,
            )
        return response.json()

    @classmethod
    def _upload_photo(
        cls,
        client: MetaBaseClient,
        page_id: str,
        asset: Any,
        target: Any = None,
        caption: str = '',
        published: bool = True,
    ) -> dict[str, Any]:
        public_url = resolve_public_media_url(asset, target=target)
        if public_url:
            payload: dict[str, Any] = {
                'url': public_url,
                'published': published,
            }
            if caption and published:
                payload['caption'] = caption
            return client.request(
                'POST',
                f"{page_id}/photos",
                json_data=payload,
                retry_on_timeout=False,
            )

        local_path = asset.stored_file.path
        data: dict[str, Any] = {'published': 'true' if published else 'false'}
        if caption and published:
            data['caption'] = caption
        return cls._post_multipart_file(
            client=client,
            path=f"{page_id}/photos",
            file_path=local_path,
            data=data,
            mime_type=getattr(asset, 'mime_type', '') or 'image/jpeg',
        )

    @classmethod
    def publish_target(cls, target: Any) -> dict[str, Any]:
        """
        Publishes a SocialPostTarget to its connected Facebook Page.
        All publishing POSTs set retry_on_timeout=False to prevent duplicate posts.
        """
        connection = target.channel_connection
        page_id = connection.external_account_id
        if not page_id:
            raise ValidationError("Connected Facebook Page is missing external_account_id.")

        client = cls._build_client(connection)
        text = target.rendered_text()
        link_url = (target.link_url or target.post.link_url or '').strip()
        assets = list(target.media_assets.order_by('id'))
        fmt = target.media_format

        response_data: dict[str, Any] = {}
        provider_post_id = ''

        if fmt == 'TEXT':
            if not text:
                raise ValidationError("Facebook text post requires non-empty caption or hashtags.")
            response_data = client.request(
                'POST',
                f"{page_id}/feed",
                json_data={'message': text},
                retry_on_timeout=False,
            )
            provider_post_id = str(response_data.get('id') or '')

        elif fmt == 'LINK':
            if not link_url or not link_url.startswith(('http://', 'https://')):
                raise ValidationError("Facebook link post requires a valid http(s) URL.")
            payload: dict[str, Any] = {'link': link_url}
            if text:
                payload['message'] = text
            response_data = client.request(
                'POST',
                f"{page_id}/feed",
                json_data=payload,
                retry_on_timeout=False,
            )
            provider_post_id = str(response_data.get('id') or '')

        elif fmt == 'IMAGE':
            if not assets:
                raise ValidationError("Facebook image post requires an attached image asset.")
            response_data = cls._upload_photo(
                client=client,
                page_id=page_id,
                asset=assets[0],
                target=target,
                caption=text,
                published=True,
            )
            provider_post_id = str(response_data.get('post_id') or response_data.get('id') or '')

        elif fmt == 'CAROUSEL':
            if len(assets) < 2 or len(assets) > 10:
                raise ValidationError("Facebook multi-image post requires between 2 and 10 images.")
            attached_media = []
            for asset in assets[:10]:
                if getattr(asset, 'media_type', '') != 'IMAGE':
                    raise ValidationError("Facebook carousel posts currently support images only.")
                staged = cls._upload_photo(
                    client=client,
                    page_id=page_id,
                    asset=asset,
                    target=target,
                    caption='',
                    published=False,
                )
                photo_id = staged.get('id')
                if not photo_id:
                    raise MetaAPIError("Facebook staged photo upload did not return an ID.")
                attached_media.append({'media_fbid': str(photo_id)})

            feed_payload: dict[str, Any] = {'attached_media': attached_media}
            if text:
                feed_payload['message'] = text
            response_data = client.request(
                'POST',
                f"{page_id}/feed",
                json_data=feed_payload,
                retry_on_timeout=False,
            )
            provider_post_id = str(response_data.get('id') or '')

        elif fmt == 'VIDEO':
            if not assets or getattr(assets[0], 'media_type', '') != 'VIDEO':
                raise ValidationError("Facebook video post requires a video asset.")
            asset = assets[0]
            public_url = resolve_public_media_url(asset, target=target)
            if public_url:
                vid_payload: dict[str, Any] = {'file_url': public_url}
                if text:
                    vid_payload['description'] = text
                response_data = client.request(
                    'POST',
                    f"{page_id}/videos",
                    json_data=vid_payload,
                    retry_on_timeout=False,
                )
            else:
                vid_data = {'description': text} if text else {}
                response_data = cls._post_multipart_file(
                    client=client,
                    path=f"{page_id}/videos",
                    file_path=asset.stored_file.path,
                    data=vid_data,
                    mime_type=getattr(asset, 'mime_type', '') or 'video/mp4',
                )
            raw_vid_id = str(response_data.get('id') or '')
            provider_post_id = raw_vid_id if '_' in raw_vid_id or not raw_vid_id else f"{page_id}_{raw_vid_id}"
        else:
            raise ValidationError(f"Unsupported Facebook media format: {fmt}")

        if not provider_post_id:
            raise MetaAPIError("Facebook Graph API did not return a published post ID.")

        permalink = f"https://www.facebook.com/{provider_post_id}"
        try:
            meta_info = client.request(
                'GET',
                provider_post_id,
                params={'fields': 'permalink_url'},
                retry_on_timeout=True,
            )
            if meta_info.get('permalink_url'):
                permalink = str(meta_info['permalink_url'])
        except MetaAPIError:
            pass

        first_comment_warning = ''
        first_comment = (target.first_comment or target.post.first_comment or '').strip()
        if first_comment:
            try:
                client.request(
                    'POST',
                    f"{provider_post_id}/comments",
                    json_data={'message': first_comment},
                    retry_on_timeout=False,
                )
            except (MetaAPIError, MetaAmbiguousTimeoutError) as exc:
                first_comment_warning = f"First comment failed: {exc}"
                logger.warning("Facebook first comment failed for post %s: %s", provider_post_id, exc)

        return {
            'provider_post_id': provider_post_id,
            'provider_permalink': permalink,
            'provider_response': response_data,
            'first_comment_warning': first_comment_warning,
        }

    @classmethod
    def reconcile_recent_feed_post(cls, target: Any) -> dict[str, Any]:
        """
        Read-only provider lookup after an ambiguous timeout on Facebook Page publishing.
        Inspects recent Page posts to check if an identical caption was already persisted.
        Never fabricates a post ID.
        """
        connection = target.channel_connection
        page_id = connection.external_account_id
        if not page_id:
            return {'found': False, 'reason': 'Missing Facebook Page ID.'}

        client = cls._build_client(connection)
        expected_text = (target.rendered_text() or '').strip()
        if not expected_text:
            return {'found': False, 'reason': 'No caption text available for feed matching.'}

        try:
            feed = client.request(
                'GET',
                f"{page_id}/posts",
                params={'fields': 'id,message,permalink_url,created_time', 'limit': 10},
                retry_on_timeout=True,
            )
        except MetaAPIError as exc:
            return {'found': False, 'reason': f"Provider lookup failed: {exc}"}

        cutoff = timezone.now() - timedelta(minutes=30)
        for item in feed.get('data', []):
            msg = (item.get('message') or '').strip()
            created_raw = item.get('created_time') or ''
            if msg == expected_text and item.get('id'):
                if created_raw:
                    try:
                        created_dt = timezone.datetime.fromisoformat(created_raw.replace('Z', '+00:00'))
                        if created_dt < cutoff:
                            continue
                    except Exception:
                        pass
                return {
                    'found': True,
                    'provider_post_id': str(item['id']),
                    'provider_permalink': str(item.get('permalink_url') or f"https://www.facebook.com/{item['id']}"),
                    'provider_response': item,
                }

        return {'found': False, 'reason': 'No matching recent post found on Facebook Page feed.'}

    @classmethod
    def fetch_post_insights(cls, connection: ChannelConnection, provider_post_id: str) -> dict[str, Any]:
        """
        Fetches post engagement and Graph API v22.0+ Page post insights (`post_media_view`).
        Legacy `post_impressions*` metrics are deprecated in v22.0 and are NOT requested.
        Distinguishes unavailable metrics (None) from genuine zero (0).
        """
        client = cls._build_client(connection)
        metrics: dict[str, Any] = {
            'metric_source': 'META_GRAPH_API',
            'reach': None,
            'impressions': None,
            'engagement': None,
            'likes_reactions': None,
            'comments_count': None,
            'shares_count': None,
            'saves_count': None,
            'video_views': None,
            'raw_metrics': {},
            'metric_definitions': {
                'video_views': 'post_media_view (Meta Graph API v22.0+)',
                'likes_reactions': 'reactions.summary.total_count',
                'comments_count': 'comments.summary.total_count',
                'shares_count': 'shares.count',
            },
        }
        any_fetched = False

        try:
            summary = client.request(
                'GET',
                provider_post_id,
                params={
                    'fields': 'permalink_url,shares,reactions.summary(true).limit(0),comments.summary(true).limit(0)'
                },
                retry_on_timeout=True,
            )
            metrics['raw_metrics']['summary'] = summary
            if 'reactions' in summary:
                metrics['likes_reactions'] = int(summary['reactions'].get('summary', {}).get('total_count', 0))
                any_fetched = True
            if 'comments' in summary:
                metrics['comments_count'] = int(summary['comments'].get('summary', {}).get('total_count', 0))
                any_fetched = True
            if 'shares' in summary:
                metrics['shares_count'] = int(summary['shares'].get('count', 0))
                any_fetched = True
        except MetaAPIError as exc:
            metrics['raw_metrics']['summary_error'] = str(exc)

        # Query Graph API v22.0+ post_media_view safely
        try:
            ins = client.request(
                'GET',
                f"{provider_post_id}/insights",
                params={'metric': 'post_media_view'},
                retry_on_timeout=True,
            )
            metrics['raw_metrics']['insights'] = ins
            for entry in ins.get('data', []):
                name = entry.get('name')
                values = entry.get('values') or []
                val = values[0].get('value') if values else None
                if val is not None and isinstance(val, (int, float)):
                    any_fetched = True
                    if name == 'post_media_view':
                        metrics['video_views'] = int(val)
        except MetaAPIError as exc:
            metrics['raw_metrics']['insights_error'] = str(exc)

        parts = [v for v in (metrics['likes_reactions'], metrics['comments_count'], metrics['shares_count']) if v is not None]
        if parts:
            metrics['engagement'] = sum(parts)

        if not any_fetched:
            metrics['metric_source'] = 'UNAVAILABLE'
        return metrics
