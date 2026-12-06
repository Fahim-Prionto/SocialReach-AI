"""
Instagram Professional publishing, quota, reconciliation, & insights service
via official Meta Content Publishing API v22.0+.
Supports Facebook Login (graph.facebook.com) and Instagram Login (graph.instagram.com).
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any, Callable

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import (
    MetaAPIError,
    MetaAmbiguousTimeoutError,
    MetaBaseClient,
)
from .facebook_publishing_service import resolve_public_media_url

logger = logging.getLogger(__name__)


class InstagramPublishingService:
    """Publishes approved media containers to Instagram Professional accounts."""

    DEFAULT_POLL_INTERVAL_SECONDS = 2.0
    DEFAULT_MAX_POLLS = 10

    @staticmethod
    def _build_client(connection: ChannelConnection) -> MetaBaseClient:
        token = connection.get_access_token()
        if not token:
            raise MetaAPIError("Missing Instagram access token.", status_code=401, error_code=190)
        return MetaBaseClient(access_token=token, base_host=connection.api_host or None)

    @staticmethod
    def _require_public_url(asset: Any, target: Any = None) -> str:
        public_url = resolve_public_media_url(asset, target=target)
        if not public_url:
            raise ValidationError(
                "Instagram publishing requires a publicly reachable HTTPS media URL. "
                "Configure HTTPS SITE_URL / CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL or cloud storage."
            )
        return public_url

    @classmethod
    def check_publishing_quota(cls, connection: ChannelConnection) -> dict[str, Any]:
        """Queries GET /{ig_id}/content_publishing_limit?fields=quota_usage,config."""
        ig_id = connection.external_account_id
        if not ig_id:
            return {'ok': False, 'error': 'Missing IG account ID'}
        client = cls._build_client(connection)
        try:
            resp = client.request(
                'GET',
                f"{ig_id}/content_publishing_limit",
                params={'fields': 'quota_usage,config'},
                retry_on_timeout=True,
            )
            data_list = resp.get('data') or [resp]
            info = data_list[0] if data_list else {}
            usage = info.get('quota_usage')
            total = (info.get('config') or {}).get('quota_total')
            return {'ok': True, 'quota_usage': usage, 'quota_total': total, 'raw': info}
        except MetaAPIError as exc:
            return {'ok': False, 'error': str(exc)}

    @classmethod
    def check_container_status(cls, client: MetaBaseClient, container_id: str) -> dict[str, Any]:
        return client.request(
            'GET',
            container_id,
            params={'fields': 'status_code,status'},
            retry_on_timeout=True,
        )

    @classmethod
    def wait_for_container(
        cls,
        client: MetaBaseClient,
        container_id: str,
        max_polls: int = DEFAULT_MAX_POLLS,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> dict[str, Any]:
        last_status: dict[str, Any] = {}
        for attempt in range(max_polls):
            last_status = cls.check_container_status(client, container_id)
            code = str(last_status.get('status_code') or 'FINISHED').upper()
            if code == 'FINISHED':
                return last_status
            if code in ('ERROR', 'EXPIRED'):
                raise MetaAPIError(
                    f"Instagram media container {container_id} failed with status {code}: "
                    f"{last_status.get('status', '')}",
                    status_code=400,
                    error_code=24,
                    error_subcode=2207008 if code == 'EXPIRED' else 0,
                )
            if attempt + 1 < max_polls and poll_interval > 0:
                sleep_fn(poll_interval)
        raise MetaAPIError(
            f"Instagram media container {container_id} did not reach FINISHED state "
            f"(last status: {last_status.get('status_code', 'UNKNOWN')}).",
            status_code=408,
        )

    @classmethod
    def publish_target(
        cls,
        target: Any,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        max_polls: int = DEFAULT_MAX_POLLS,
    ) -> dict[str, Any]:
        """
        Executes two-step Instagram container creation & media_publish flow.
        Persists provider_container_id before media_publish for ambiguous-timeout reconciliation.
        """
        connection = target.channel_connection
        ig_id = connection.external_account_id
        if not ig_id:
            raise ValidationError("Connected Instagram account is missing external_account_id.")

        fmt = target.media_format
        if fmt in ('TEXT', 'LINK'):
            raise ValidationError("Instagram Professional feed does not support text-only or clickable link posts.")

        assets = list(target.media_assets.order_by('id'))
        if not assets:
            raise ValidationError("Instagram post requires at least one media asset.")

        text = target.rendered_text()
        if len(text) > 2200:
            raise ValidationError("Instagram caption exceeds the 2,200 character limit.")

        client = cls._build_client(connection)
        container_id = ''

        if fmt == 'IMAGE':
            asset = assets[0]
            if getattr(asset, 'media_type', '') != 'IMAGE':
                raise ValidationError("Selected asset must be an image for Instagram single-image post.")
            public_url = cls._require_public_url(asset, target=target)
            created = client.request(
                'POST',
                f"{ig_id}/media",
                json_data={
                    'image_url': public_url,
                    'caption': text,
                },
                retry_on_timeout=False,
            )
            container_id = str(created.get('id') or '')

        elif fmt in ('VIDEO', 'REEL'):
            asset = assets[0]
            if getattr(asset, 'media_type', '') != 'VIDEO':
                raise ValidationError("Selected asset must be a video for Instagram Reel/Video.")
            public_url = cls._require_public_url(asset, target=target)
            created = client.request(
                'POST',
                f"{ig_id}/media",
                json_data={
                    'media_type': 'REELS',
                    'video_url': public_url,
                    'caption': text,
                    'share_to_feed': True,
                },
                retry_on_timeout=False,
            )
            container_id = str(created.get('id') or '')

        elif fmt == 'CAROUSEL':
            if len(assets) < 2 or len(assets) > 10:
                raise ValidationError("Instagram carousel posts require between 2 and 10 media assets.")
            child_ids: list[str] = []
            for asset in assets:
                public_url = cls._require_public_url(asset, target=target)
                item_payload: dict[str, Any] = {'is_carousel_item': True}
                if getattr(asset, 'media_type', '') == 'VIDEO':
                    item_payload['media_type'] = 'VIDEO'
                    item_payload['video_url'] = public_url
                else:
                    item_payload['image_url'] = public_url

                child = client.request(
                    'POST',
                    f"{ig_id}/media",
                    json_data=item_payload,
                    retry_on_timeout=False,
                )
                child_id = str(child.get('id') or '')
                if not child_id:
                    raise MetaAPIError("Instagram failed to return carousel child container ID.")
                if getattr(asset, 'media_type', '') == 'VIDEO':
                    cls.wait_for_container(
                        client,
                        child_id,
                        max_polls=max_polls,
                        poll_interval=poll_interval,
                    )
                child_ids.append(child_id)

            parent = client.request(
                'POST',
                f"{ig_id}/media",
                json_data={
                    'media_type': 'CAROUSEL',
                    'children': ','.join(child_ids),
                    'caption': text,
                },
                retry_on_timeout=False,
            )
            container_id = str(parent.get('id') or '')
        else:
            raise ValidationError(f"Unsupported Instagram media format: {fmt}")

        if not container_id:
            raise MetaAPIError("Instagram Graph API did not return a creation container ID.")

        if hasattr(target, 'pk') and target.pk:
            target.provider_container_id = container_id
            target.save(update_fields=['provider_container_id', 'updated_at'])

        cls.wait_for_container(
            client,
            container_id,
            max_polls=max_polls,
            poll_interval=poll_interval,
        )

        # Final publish — strictly retry_on_timeout=False to prevent duplicate IG posts
        published = client.request(
            'POST',
            f"{ig_id}/media_publish",
            json_data={'creation_id': container_id},
            retry_on_timeout=False,
        )
        media_id = str(published.get('id') or '')
        if not media_id:
            raise MetaAPIError("Instagram media_publish did not return a published media ID.")

        permalink = ''
        try:
            info = client.request(
                'GET',
                media_id,
                params={'fields': 'id,permalink'},
                retry_on_timeout=True,
            )
            permalink = str(info.get('permalink') or '')
        except MetaAPIError:
            pass

        first_comment_warning = ''
        first_comment = (target.first_comment or target.post.first_comment or '').strip()
        if first_comment:
            try:
                client.request(
                    'POST',
                    f"{media_id}/comments",
                    json_data={'message': first_comment},
                    retry_on_timeout=False,
                )
            except (MetaAPIError, MetaAmbiguousTimeoutError) as exc:
                first_comment_warning = f"First comment failed: {exc}"
                logger.warning("Instagram first comment failed for media %s: %s", media_id, exc)

        return {
            'provider_post_id': media_id,
            'provider_container_id': container_id,
            'provider_permalink': permalink,
            'provider_response': published,
            'first_comment_warning': first_comment_warning,
        }

    @classmethod
    def reconcile_container_or_recent_media(cls, target: Any) -> dict[str, Any]:
        """
        Read-only lookup after an ambiguous timeout on Instagram media_publish.
        Checks saved container status (`PUBLISHED` / `ERROR` / `EXPIRED`) and recent IG media
        for matching caption within a 30-minute window. Never republishes or fabricates IDs.
        """
        connection = target.channel_connection
        ig_id = connection.external_account_id
        if not ig_id:
            return {'found': False, 'reason': 'Missing Instagram account ID.'}

        client = cls._build_client(connection)
        container_status = ''
        if target.provider_container_id:
            try:
                c_info = cls.check_container_status(client, target.provider_container_id)
                container_status = str(c_info.get('status_code') or '').upper()
            except MetaAPIError:
                container_status = ''

        expected_text = (target.rendered_text() or '').strip()
        try:
            media_resp = client.request(
                'GET',
                f"{ig_id}/media",
                params={'fields': 'id,caption,permalink,timestamp', 'limit': 10},
                retry_on_timeout=True,
            )
        except MetaAPIError as exc:
            return {
                'found': False,
                'container_status': container_status,
                'reason': f"Provider media lookup failed: {exc}",
            }

        cutoff = timezone.now() - timedelta(minutes=30)
        for item in media_resp.get('data', []):
            cap = (item.get('caption') or '').strip()
            ts_raw = item.get('timestamp') or ''
            if cap == expected_text and item.get('id'):
                if ts_raw:
                    try:
                        ts_dt = timezone.datetime.fromisoformat(ts_raw.replace('Z', '+00:00'))
                        if ts_dt < cutoff:
                            continue
                    except Exception:
                        pass
                return {
                    'found': True,
                    'container_status': container_status or 'PUBLISHED',
                    'provider_post_id': str(item['id']),
                    'provider_permalink': str(item.get('permalink') or ''),
                    'provider_response': item,
                }

        return {
            'found': False,
            'container_status': container_status,
            'reason': f"No matching recent IG media found (container_status={container_status or 'UNKNOWN'}).",
        }

    @classmethod
    def fetch_post_insights(cls, connection: ChannelConnection, provider_post_id: str) -> dict[str, Any]:
        """
        Fetches Graph API v22.0+ Instagram media counts and insights (`views`, `reach`,
        `saved`, `shares`, `total_interactions`) with per-metric resilience.
        Legacy `impressions` and `plays` metrics are deprecated in v22.0 and NOT requested.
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
                'reach': 'IG media insights reach',
                'likes_reactions': 'IG media like_count',
                'comments_count': 'IG media comments_count',
                'saves_count': 'IG media insights saved',
                'shares_count': 'IG media insights shares',
                'video_views': 'IG media insights views (unified v22.0+)',
            },
        }
        any_fetched = False

        try:
            summary = client.request(
                'GET',
                provider_post_id,
                params={'fields': 'id,like_count,comments_count,permalink'},
                retry_on_timeout=True,
            )
            metrics['raw_metrics']['summary'] = summary
            if summary.get('like_count') is not None:
                metrics['likes_reactions'] = int(summary['like_count'])
                any_fetched = True
            if summary.get('comments_count') is not None:
                metrics['comments_count'] = int(summary['comments_count'])
                any_fetched = True
        except MetaAPIError as exc:
            metrics['raw_metrics']['summary_error'] = str(exc)

        def _ingest_insights_entries(ins_payload: dict[str, Any]) -> None:
            nonlocal any_fetched
            for entry in ins_payload.get('data', []):
                name = entry.get('name')
                values = entry.get('values') or []
                val = values[0].get('value') if values else None
                if val is not None and isinstance(val, (int, float)):
                    any_fetched = True
                    if name == 'reach':
                        metrics['reach'] = int(val)
                    elif name == 'saved':
                        metrics['saves_count'] = int(val)
                    elif name == 'shares':
                        metrics['shares_count'] = int(val)
                    elif name == 'total_interactions':
                        metrics['engagement'] = int(val)
                    elif name == 'views':
                        metrics['video_views'] = int(val)

        insight_metric_list = ['reach', 'saved', 'shares', 'total_interactions', 'views']
        try:
            ins = client.request(
                'GET',
                f"{provider_post_id}/insights",
                params={'metric': ','.join(insight_metric_list)},
                retry_on_timeout=True,
            )
            metrics['raw_metrics']['insights'] = ins
            _ingest_insights_entries(ins)
        except MetaAPIError as exc:
            # Batch call can fail if any single metric is unsupported for that media format/type;
            # fall back to resilient per-metric lookup without discarding supported metrics.
            metrics['raw_metrics']['insights_batch_error'] = str(exc)
            metrics['raw_metrics']['insights_per_metric'] = {}
            for m_name in insight_metric_list:
                try:
                    single = client.request(
                        'GET',
                        f"{provider_post_id}/insights",
                        params={'metric': m_name},
                        retry_on_timeout=True,
                    )
                    metrics['raw_metrics']['insights_per_metric'][m_name] = single
                    _ingest_insights_entries(single)
                except MetaAPIError as m_exc:
                    metrics['raw_metrics']['insights_per_metric'][m_name] = {'error': str(m_exc)}

        if metrics['engagement'] is None:
            parts = [
                v for v in (
                    metrics['likes_reactions'],
                    metrics['comments_count'],
                    metrics['shares_count'],
                    metrics['saves_count'],
                ) if v is not None
            ]
            if parts:
                metrics['engagement'] = sum(parts)

        if not any_fetched:
            metrics['metric_source'] = 'UNAVAILABLE'
        return metrics
