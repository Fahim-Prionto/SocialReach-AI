"""
Content Analytics & Meta Insights Service.
Strictly separates locally tracked publishing metrics from provider-sourced Meta Graph API metrics,
and marks unavailable metrics explicitly as None (UNAVAILABLE) rather than fabricating data.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal
from typing import Any, Optional

from django.db.models import Count
from django.utils import timezone

from apps.content_studio.models import (
    SocialPost,
    SocialPostInsight,
    SocialPostTarget,
)
from apps.content_studio.services.account_service import SocialAccountCapabilityService
from apps.content_studio.services.facebook_publishing_service import FacebookPublishingService
from apps.content_studio.services.instagram_publishing_service import InstagramPublishingService

logger = logging.getLogger(__name__)


class ContentAnalyticsService:
    """Computes Content Studio dashboard KPIs, publishing metrics, and provider insights."""

    @classmethod
    def get_dashboard_summary(cls, business) -> dict[str, Any]:
        now = timezone.now()
        next_week = now + timedelta(days=7)

        posts_qs = SocialPost.objects.filter(business=business)
        status_counts = {
            row['status']: row['total']
            for row in posts_qs.values('status').annotate(total=Count('id'))
        }

        accounts = SocialAccountCapabilityService.get_business_accounts(business)
        publishable_count = sum(1 for a in accounts if a.can_publish)

        upcoming_posts = list(
            posts_qs.filter(
                status=SocialPost.Status.SCHEDULED,
                scheduled_at__gte=now,
                scheduled_at__lte=next_week,
            )
            .select_related('category')
            .prefetch_related('targets__channel_connection')
            .order_by('scheduled_at')[:8]
        )

        recent_posts = list(
            posts_qs.select_related('category', 'created_by')
            .prefetch_related('targets__channel_connection')
            .order_by('-updated_at')[:8]
        )

        attention_targets = list(
            SocialPostTarget.objects.filter(
                business=business,
                status__in=[SocialPostTarget.TargetStatus.FAILED, SocialPostTarget.TargetStatus.PUBLISHING],
            )
            .filter(
                dispatch_outcome__in=[
                    SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE,
                    SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE,
                    SocialPostTarget.DispatchOutcome.REJECTED,
                    SocialPostTarget.DispatchOutcome.UNKNOWN,
                ]
            )
            .select_related('post', 'channel_connection')
            .order_by('-updated_at')[:10]
        )

        return {
            'total_posts': sum(status_counts.values()),
            'draft_count': status_counts.get(SocialPost.Status.DRAFT, 0),
            'pending_approval_count': status_counts.get(SocialPost.Status.PENDING_APPROVAL, 0),
            'scheduled_count': status_counts.get(SocialPost.Status.SCHEDULED, 0),
            'published_count': status_counts.get(SocialPost.Status.PUBLISHED, 0)
            + status_counts.get(SocialPost.Status.PARTIALLY_PUBLISHED, 0),
            'failed_count': status_counts.get(SocialPost.Status.FAILED, 0),
            'cancelled_count': status_counts.get(SocialPost.Status.CANCELLED, 0),
            'upcoming_7d_count': posts_qs.filter(
                status=SocialPost.Status.SCHEDULED,
                scheduled_at__gte=now,
                scheduled_at__lte=next_week,
            ).count(),
            'connected_accounts_count': len(accounts),
            'publishable_accounts_count': publishable_count,
            'accounts': accounts,
            'upcoming_posts': upcoming_posts,
            'recent_posts': recent_posts,
            'attention_targets': attention_targets,
        }

    @classmethod
    def refresh_target_insights(cls, target: SocialPostTarget) -> Optional[SocialPostInsight]:
        if not target.provider_post_id or target.status != SocialPostTarget.TargetStatus.PUBLISHED:
            return None

        try:
            if target.platform == SocialPostTarget.Platform.FACEBOOK:
                data = FacebookPublishingService.fetch_post_insights(
                    target.channel_connection,
                    target.provider_post_id,
                )
            elif target.platform == SocialPostTarget.Platform.INSTAGRAM:
                data = InstagramPublishingService.fetch_post_insights(
                    target.channel_connection,
                    target.provider_post_id,
                )
            else:
                return None
        except Exception as exc:
            logger.warning("Insight sync error for target %s: %s", target.id, exc)
            data = {
                'metric_source': SocialPostInsight.MetricSource.UNAVAILABLE,
                'reach': None,
                'impressions': None,
                'engagement': None,
                'likes_reactions': None,
                'comments_count': None,
                'shares_count': None,
                'saves_count': None,
                'video_views': None,
                'raw_metrics': {'sync_error': str(exc)},
                'metric_definitions': {},
            }

        metric_source = data.get('metric_source', SocialPostInsight.MetricSource.UNAVAILABLE)
        latest_existing = target.insights.order_by('-retrieved_at').first()
        latest_valid = target.insights.filter(
            metric_source=SocialPostInsight.MetricSource.META_GRAPH_API
        ).order_by('-retrieved_at').first()

        # Never overwrite or hide valid previous values on a failed/unavailable API sync
        if metric_source == SocialPostInsight.MetricSource.UNAVAILABLE and latest_valid is not None:
            logger.warning(
                "Insight sync unavailable for target %s; preserving previous valid snapshot #%s.",
                target.id,
                latest_valid.id,
            )
            return latest_valid

        # Deduplicate repeated identical syncs
        if latest_existing is not None and latest_existing.metric_source == metric_source:
            same_values = (
                latest_existing.reach == data.get('reach')
                and latest_existing.impressions == data.get('impressions')
                and latest_existing.engagement == data.get('engagement')
                and latest_existing.likes_reactions == data.get('likes_reactions')
                and latest_existing.comments_count == data.get('comments_count')
                and latest_existing.shares_count == data.get('shares_count')
                and latest_existing.saves_count == data.get('saves_count')
                and latest_existing.video_views == data.get('video_views')
            )
            if same_values:
                latest_existing.retrieved_at = timezone.now()
                latest_existing.raw_metrics = data.get('raw_metrics', latest_existing.raw_metrics)
                latest_existing.save(update_fields=['retrieved_at', 'raw_metrics'])
                return latest_existing

        return SocialPostInsight.objects.create(
            business=target.business,
            target=target,
            platform=target.platform,
            provider_post_id=target.provider_post_id,
            metric_source=metric_source,
            reach=data.get('reach'),
            impressions=data.get('impressions'),
            engagement=data.get('engagement'),
            likes_reactions=data.get('likes_reactions'),
            comments_count=data.get('comments_count'),
            shares_count=data.get('shares_count'),
            saves_count=data.get('saves_count'),
            video_views=data.get('video_views'),
            raw_metrics=data.get('raw_metrics', {}),
            metric_definitions=data.get('metric_definitions', {}),
            retrieved_at=timezone.now(),
        )

    @classmethod
    def refresh_business_insights(cls, business, days: int = 30, limit: int = 50) -> dict[str, int]:
        cutoff = timezone.now() - timedelta(days=days)
        targets = (
            SocialPostTarget.objects.filter(
                business=business,
                status=SocialPostTarget.TargetStatus.PUBLISHED,
                published_at__gte=cutoff,
            )
            .exclude(provider_post_id='')
            .select_related('channel_connection')
            .order_by('-published_at')[:limit]
        )
        synced = 0
        unavailable = 0
        for target in targets:
            ins = cls.refresh_target_insights(target)
            if ins is not None:
                if ins.metric_source == SocialPostInsight.MetricSource.META_GRAPH_API:
                    synced += 1
                else:
                    unavailable += 1
        return {'synced': synced, 'unavailable': unavailable}

    @classmethod
    def get_analytics_report(cls, business, days: int = 30, platform: str = '') -> dict[str, Any]:
        cutoff = timezone.now() - timedelta(days=days)
        posts_qs = SocialPost.objects.filter(business=business, created_at__gte=cutoff)
        targets_qs = SocialPostTarget.objects.filter(business=business, created_at__gte=cutoff)
        if platform:
            posts_qs = posts_qs.filter(targets__platform=platform).distinct()
            targets_qs = targets_qs.filter(platform=platform)

        post_status_counts = {
            row['status']: row['total']
            for row in posts_qs.values('status').annotate(total=Count('id'))
        }
        platform_counts = {
            row['platform']: row['total']
            for row in targets_qs.values('platform').annotate(total=Count('id'))
        }
        format_counts = {
            row['media_format']: row['total']
            for row in targets_qs.values('media_format').annotate(total=Count('id'))
        }

        published_targets = list(
            targets_qs.filter(status=SocialPostTarget.TargetStatus.PUBLISHED)
            .select_related('post', 'channel_connection')
            .order_by('-published_at')
        )

        # Gather latest insight snapshot per published target
        total_reach = 0
        has_reach = False
        total_impressions = 0
        has_impressions = False
        total_likes = 0
        has_likes = False
        total_comments = 0
        has_comments = False
        total_shares = 0
        has_shares = False
        total_saves = 0
        has_saves = False
        total_video_views = 0
        has_video_views = False
        total_engagement = 0
        has_engagement = False
        provider_synced_targets = 0
        unavailable_targets = 0
        last_synced_at = None
        top_posts = []
        per_platform: dict[str, dict[str, Any]] = {}
        per_account: dict[int, dict[str, Any]] = {}

        for target in published_targets:
            latest = target.insights.filter(
                metric_source=SocialPostInsight.MetricSource.META_GRAPH_API
            ).order_by('-retrieved_at').first()
            plat_bucket = per_platform.setdefault(target.platform, {
                'platform': target.platform,
                'published_count': 0,
                'synced_count': 0,
                'reach': 0,
                'engagement': 0,
                'video_views': 0,
            })
            plat_bucket['published_count'] += 1

            conn = target.channel_connection
            acct_bucket = per_account.setdefault(conn.id, {
                'account_id': conn.id,
                'account_name': conn.display_name,
                'platform': target.platform,
                'published_count': 0,
                'synced_count': 0,
                'reach': 0,
                'engagement': 0,
                'video_views': 0,
            })
            acct_bucket['published_count'] += 1

            if latest:
                provider_synced_targets += 1
                plat_bucket['synced_count'] += 1
                acct_bucket['synced_count'] += 1
                if last_synced_at is None or latest.retrieved_at > last_synced_at:
                    last_synced_at = latest.retrieved_at
                if latest.reach is not None:
                    total_reach += latest.reach
                    has_reach = True
                    plat_bucket['reach'] += latest.reach
                    acct_bucket['reach'] += latest.reach
                if latest.impressions is not None:
                    total_impressions += latest.impressions
                    has_impressions = True
                if latest.likes_reactions is not None:
                    total_likes += latest.likes_reactions
                    has_likes = True
                if latest.comments_count is not None:
                    total_comments += latest.comments_count
                    has_comments = True
                if latest.shares_count is not None:
                    total_shares += latest.shares_count
                    has_shares = True
                if latest.saves_count is not None:
                    total_saves += latest.saves_count
                    has_saves = True
                if latest.video_views is not None:
                    total_video_views += latest.video_views
                    has_video_views = True
                    plat_bucket['video_views'] += latest.video_views
                    acct_bucket['video_views'] += latest.video_views
                if latest.engagement is not None:
                    total_engagement += latest.engagement
                    has_engagement = True
                    plat_bucket['engagement'] += latest.engagement
                    acct_bucket['engagement'] += latest.engagement
            else:
                unavailable_targets += 1

            top_posts.append({
                'post': target.post,
                'target': target,
                'insight': latest,
                'score': (
                    (latest.engagement or 0)
                    + (latest.reach or 0)
                    + (latest.likes_reactions or 0)
                ) if latest else 0,
            })

        top_posts.sort(key=lambda item: item['score'], reverse=True)

        eng_rate: Optional[Decimal] = None
        denom = total_reach if has_reach and total_reach > 0 else (total_impressions if has_impressions and total_impressions > 0 else 0)
        if denom > 0 and has_engagement:
            eng_rate = ((Decimal(total_engagement) / Decimal(denom)) * Decimal('100.00')).quantize(Decimal('0.01'))

        # Publishing status timeline (daily buckets for chart)
        daily_map: dict[str, dict[str, int]] = {}
        for target in targets_qs.only('status', 'published_at', 'created_at', 'scheduled_at'):
            ref_dt = target.published_at or target.scheduled_at or target.created_at
            key = ref_dt.date().isoformat()
            bucket = daily_map.setdefault(key, {'published': 0, 'failed': 0, 'scheduled': 0})
            if target.status == SocialPostTarget.TargetStatus.PUBLISHED:
                bucket['published'] += 1
            elif target.status == SocialPostTarget.TargetStatus.FAILED:
                bucket['failed'] += 1
            elif target.status == SocialPostTarget.TargetStatus.SCHEDULED:
                bucket['scheduled'] += 1

        timeline_labels = sorted(daily_map.keys())

        return {
            'days': days,
            'platform_filter': platform,
            'local_metrics': {
                'metric_source': 'LOCAL_PLATFORM_RECORDS',
                'total_posts': posts_qs.count(),
                'total_targets': targets_qs.count(),
                'published_targets': len(published_targets),
                'failed_targets': targets_qs.filter(status=SocialPostTarget.TargetStatus.FAILED).count(),
                'scheduled_targets': targets_qs.filter(status=SocialPostTarget.TargetStatus.SCHEDULED).count(),
                'post_status_counts': post_status_counts,
                'platform_counts': platform_counts,
                'format_counts': format_counts,
                'timeline_labels': timeline_labels,
                'timeline_published': [daily_map[k]['published'] for k in timeline_labels],
                'timeline_failed': [daily_map[k]['failed'] for k in timeline_labels],
                'timeline_scheduled': [daily_map[k]['scheduled'] for k in timeline_labels],
            },
            'provider_metrics': {
                'metric_source': 'META_GRAPH_API',
                'synced_targets_count': provider_synced_targets,
                'unavailable_targets_count': unavailable_targets,
                'last_synced_at': last_synced_at,
                'total_reach': total_reach if has_reach else None,
                'total_impressions': total_impressions if has_impressions else None,
                'total_likes': total_likes if has_likes else None,
                'total_comments': total_comments if has_comments else None,
                'total_shares': total_shares if has_shares else None,
                'total_saves': total_saves if has_saves else None,
                'total_video_views': total_video_views if has_video_views else None,
                'total_engagement': total_engagement if has_engagement else None,
                'engagement_rate': eng_rate,
                'per_platform': list(per_platform.values()),
                'per_account': list(per_account.values()),
                'definition_note': (
                    'Metrics below are retrieved directly from the Meta Graph API where permitted. '
                    'Values shown as "Unavailable" were not returned or lacked insight permissions.'
                ),
            },
            'top_posts': top_posts[:10],
        }
