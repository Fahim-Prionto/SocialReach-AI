"""
Cross-worker distributed rate limiting service for campaign dispatch.
Uses Redis atomic sliding-minute bucket when available, with automatic fallback
to PostgreSQL CampaignDispatchAttempt counting so limits remain enforced across
multiple Celery workers even if Redis is unavailable or bypassed in tests.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Tuple

from django.conf import settings
from django.utils import timezone

from apps.campaigns.models import CampaignDispatchAttempt, CampaignSettings

logger = logging.getLogger(__name__)


class CampaignRateLimitService:
    """Enforces per-business and per-channel-connection dispatch rate limits across workers."""

    @classmethod
    def acquire_slot(cls, business, channel_connection=None) -> Tuple[bool, str]:
        """
        Attempts to consume 1 dispatch slot within the current minute window for the business
        and optional channel connection.
        Returns (allowed: bool, reason: str).
        """
        camp_settings, _ = CampaignSettings.objects.get_or_create(business=business)
        limit_per_min = max(1, int(camp_settings.rate_limit_per_minute or 60))

        # Attempt Redis coordination first for sub-millisecond cross-worker atomicity
        redis_result = cls._try_redis_slot(business.id, getattr(channel_connection, 'id', None), limit_per_min)
        if redis_result is not None:
            return redis_result

        # PostgreSQL fallback: count dispatch attempts in the last 60 seconds
        one_minute_ago = timezone.now() - timedelta(seconds=60)
        recent_biz_attempts = CampaignDispatchAttempt.objects.filter(
            business=business,
            request_timestamp__gte=one_minute_ago,
        ).count()
        if recent_biz_attempts >= limit_per_min:
            return (
                False,
                f"Business rate limit reached ({recent_biz_attempts}/{limit_per_min} msgs/min).",
            )

        if channel_connection is not None:
            recent_conn_attempts = CampaignDispatchAttempt.objects.filter(
                business=business,
                channel_type=channel_connection.channel_type,
                request_timestamp__gte=one_minute_ago,
            ).count()
            if recent_conn_attempts >= limit_per_min:
                return (
                    False,
                    f"Channel connection rate limit reached ({recent_conn_attempts}/{limit_per_min} msgs/min).",
                )

        return True, ""

    @classmethod
    def _try_redis_slot(cls, business_id: int, connection_id: int | None, limit: int) -> Tuple[bool, str] | None:
        """
        Increments Redis fixed-window minute bucket atomically.
        Returns None if Redis cannot be reached so caller falls back to PostgreSQL.
        """
        broker_url = getattr(settings, 'CELERY_BROKER_URL', '')
        if not broker_url or not broker_url.startswith('redis'):
            return None

        try:
            import redis
            client = redis.from_url(broker_url, socket_connect_timeout=0.3, socket_timeout=0.3)
            minute_bucket = int(timezone.now().timestamp() // 60)
            biz_key = f"campaign_rl:biz:{business_id}:{minute_bucket}"
            biz_count = client.incr(biz_key)
            if biz_count == 1:
                client.expire(biz_key, 90)
            if biz_count > limit:
                return False, f"Distributed business rate limit reached ({limit} msgs/min)."

            if connection_id:
                conn_key = f"campaign_rl:conn:{connection_id}:{minute_bucket}"
                conn_count = client.incr(conn_key)
                if conn_count == 1:
                    client.expire(conn_key, 90)
                if conn_count > limit:
                    return False, f"Distributed channel connection rate limit reached ({limit} msgs/min)."

            return True, ""
        except Exception as exc:
            logger.debug("Redis rate limiter unavailable (%s); falling back to PostgreSQL.", type(exc).__name__)
            return None
