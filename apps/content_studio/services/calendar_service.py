"""
Content Calendar Service supporting Month, Week, Day, and List views with
timezone normalization and drag-and-drop event serialization.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.content_studio.models import SocialPost


class ContentCalendarService:
    """Builds timezone-aware calendar grids and event feeds for Content Studio."""

    VALID_VIEWS = ('month', 'week', 'day', 'list')

    @staticmethod
    def safe_zoneinfo(tz_name: Optional[str]) -> ZoneInfo:
        try:
            return ZoneInfo(tz_name or 'UTC')
        except (ZoneInfoNotFoundError, Exception):
            return ZoneInfo('UTC')

    @classmethod
    def get_date_range(
        cls,
        view_mode: str = 'month',
        ref_date: Optional[date] = None,
        tz_name: str = 'UTC',
    ) -> tuple[datetime, datetime, date, date]:
        tz = cls.safe_zoneinfo(tz_name)
        ref = ref_date or timezone.now().astimezone(tz).date()

        if view_mode == 'day':
            start_d = ref
            end_d = ref
        elif view_mode == 'week':
            # Monday-based week
            start_d = ref - timedelta(days=ref.weekday())
            end_d = start_d + timedelta(days=6)
        elif view_mode == 'list':
            start_d = ref - timedelta(days=3)
            end_d = ref + timedelta(days=30)
        else:
            # month (include padding days for 6-row grid consistency)
            first_of_month = ref.replace(day=1)
            _, days_in_month = calendar.monthrange(ref.year, ref.month)
            last_of_month = ref.replace(day=days_in_month)
            start_d = first_of_month - timedelta(days=(first_of_month.weekday() + 1) % 7)  # Sunday start
            end_d = last_of_month + timedelta(days=(5 - last_of_month.weekday()) % 7)

        start_utc = datetime.combine(start_d, time.min, tzinfo=tz).astimezone(ZoneInfo('UTC'))
        end_utc = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=tz).astimezone(ZoneInfo('UTC'))
        return start_utc, end_utc, start_d, end_d

    @classmethod
    def get_calendar_data(
        cls,
        *,
        business,
        view_mode: str = 'month',
        ref_date: Optional[date] = None,
        tz_name: Optional[str] = None,
        platform: str = '',
        status: str = '',
        category_id: Optional[int] = None,
    ) -> dict[str, Any]:
        mode = view_mode if view_mode in cls.VALID_VIEWS else 'month'
        eff_tz_name = tz_name or business.timezone or 'UTC'
        tz = cls.safe_zoneinfo(eff_tz_name)
        ref = ref_date or timezone.now().astimezone(tz).date()
        start_utc, end_utc, start_d, end_d = cls.get_date_range(mode, ref, eff_tz_name)

        qs = (
            SocialPost.objects.filter(business=business)
            .select_related('category', 'created_by')
            .prefetch_related('targets__channel_connection')
            .filter(
                Q(scheduled_at__gte=start_utc, scheduled_at__lt=end_utc)
                | Q(scheduled_at__isnull=True, published_at__gte=start_utc, published_at__lt=end_utc)
            )
        )

        if platform:
            qs = qs.filter(targets__platform=platform).distinct()
        if status:
            qs = qs.filter(status=status)
        if category_id:
            qs = qs.filter(category_id=category_id)

        qs = qs.order_by('scheduled_at', 'published_at', 'id')

        events: list[dict[str, Any]] = []
        events_by_day: dict[str, list[dict[str, Any]]] = {}

        for post in qs:
            display_dt = post.scheduled_at or post.published_at
            if not display_dt:
                continue
            local_dt = display_dt.astimezone(tz)
            day_key = local_dt.date().isoformat()
            targets_info = [
                {
                    'id': t.id,
                    'platform': t.platform,
                    'account_name': t.channel_connection.display_name,
                    'media_format': t.media_format,
                    'status': t.status,
                }
                for t in post.targets.all()
            ]
            platforms = sorted({t['platform'] for t in targets_info})
            ev = {
                'id': post.id,
                'title': post.title,
                'caption_preview': (post.base_caption or '')[:110],
                'status': post.status,
                'status_display': post.get_status_display(),
                'approval_status': post.approval_status,
                'requires_approval': post.requires_approval,
                'scheduled_at_utc': display_dt.isoformat(),
                'local_iso': local_dt.strftime('%Y-%m-%dT%H:%M'),
                'date_key': day_key,
                'time_label': local_dt.strftime('%H:%M'),
                'timezone': eff_tz_name,
                'category_name': post.category.name if post.category else '',
                'category_color': post.category.color if post.category else '#6366f1',
                'can_reschedule': post.can_reschedule,
                'platforms': platforms,
                'targets': targets_info,
                'detail_url': reverse('content_studio_post_detail', args=[post.id]),
            }
            events.append(ev)
            events_by_day.setdefault(day_key, []).append(ev)

        # Build week/month cells
        weeks: list[list[dict[str, Any]]] = []
        cursor = start_d
        while cursor <= end_d:
            week_row = []
            for _ in range(7):
                if cursor > end_d and mode != 'month':
                    break
                d_key = cursor.isoformat()
                week_row.append({
                    'date': cursor,
                    'date_key': d_key,
                    'is_current_month': cursor.month == ref.month,
                    'is_today': cursor == timezone.now().astimezone(tz).date(),
                    'events': events_by_day.get(d_key, []),
                })
                cursor += timedelta(days=1)
            if week_row:
                weeks.append(week_row)

        if mode == 'month':
            prev_ref = (ref.replace(day=1) - timedelta(days=1)).replace(day=1)
            _, dim = calendar.monthrange(ref.year, ref.month)
            next_ref = ref.replace(day=dim) + timedelta(days=1)
        elif mode == 'week':
            prev_ref = ref - timedelta(days=7)
            next_ref = ref + timedelta(days=7)
        elif mode == 'day':
            prev_ref = ref - timedelta(days=1)
            next_ref = ref + timedelta(days=1)
        else:
            prev_ref = ref - timedelta(days=14)
            next_ref = ref + timedelta(days=14)

        return {
            'view_mode': mode,
            'reference_date': ref,
            'prev_date': prev_ref.isoformat(),
            'next_date': next_ref.isoformat(),
            'timezone': eff_tz_name,
            'start_date': start_d,
            'end_date': end_d,
            'weeks': weeks,
            'events': events,
            'events_by_day': events_by_day,
        }
