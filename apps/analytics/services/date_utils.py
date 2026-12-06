"""Timezone-aware date range and period-over-period comparison utilities."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone


DATE_PRESETS = [
    ('today', 'Today'),
    ('yesterday', 'Yesterday'),
    ('last_7_days', 'Last 7 Days'),
    ('last_30_days', 'Last 30 Days'),
    ('this_month', 'This Month'),
    ('last_month', 'Last Month'),
    ('this_quarter', 'This Quarter'),
    ('this_year', 'This Year'),
    ('custom', 'Custom Range'),
]


@dataclass(frozen=True)
class DateWindow:
    preset: str
    timezone_name: str
    start_date: date
    end_date: date
    start_dt: datetime  # UTC aware
    end_dt: datetime    # UTC aware
    prev_start_date: date
    prev_end_date: date
    prev_start_dt: datetime
    prev_end_dt: datetime

    @property
    def days_count(self) -> int:
        return max(1, (self.end_date - self.start_date).days + 1)


def get_business_tz(business) -> tuple[str, ZoneInfo]:
    tz_name = getattr(business, 'timezone', '') or 'UTC'
    try:
        return tz_name, ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, Exception):
        return 'UTC', ZoneInfo('UTC')


def resolve_date_window(
    business,
    preset: str = 'last_30_days',
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> DateWindow:
    tz_name, tz = get_business_tz(business)
    now_local = timezone.now().astimezone(tz)
    today = now_local.date()

    preset = (preset or 'last_30_days').strip().lower()
    if date_from and date_to:
        preset = 'custom'

    if preset == 'today':
        s_date, e_date = today, today
    elif preset == 'yesterday':
        y = today - timedelta(days=1)
        s_date, e_date = y, y
    elif preset == 'last_7_days':
        s_date, e_date = today - timedelta(days=6), today
    elif preset == 'this_month':
        s_date, e_date = today.replace(day=1), today
    elif preset == 'last_month':
        first_this = today.replace(day=1)
        e_date = first_this - timedelta(days=1)
        s_date = e_date.replace(day=1)
    elif preset == 'this_quarter':
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        s_date, e_date = today.replace(month=q_start_month, day=1), today
    elif preset == 'this_year':
        s_date, e_date = today.replace(month=1, day=1), today
    elif preset == 'custom' and date_from and date_to:
        s_date = min(date_from, date_to)
        e_date = max(date_from, date_to)
    else:
        preset = 'last_30_days'
        s_date, e_date = today - timedelta(days=29), today

    span_days = (e_date - s_date).days + 1
    prev_e_date = s_date - timedelta(days=1)
    prev_s_date = prev_e_date - timedelta(days=span_days - 1)

    utc = ZoneInfo('UTC')
    start_dt = datetime.combine(s_date, time.min, tzinfo=tz).astimezone(utc)
    end_dt = datetime.combine(e_date, time.max, tzinfo=tz).astimezone(utc)
    prev_start_dt = datetime.combine(prev_s_date, time.min, tzinfo=tz).astimezone(utc)
    prev_end_dt = datetime.combine(prev_e_date, time.max, tzinfo=tz).astimezone(utc)

    return DateWindow(
        preset=preset,
        timezone_name=tz_name,
        start_date=s_date,
        end_date=e_date,
        start_dt=start_dt,
        end_dt=end_dt,
        prev_start_date=prev_s_date,
        prev_end_date=prev_e_date,
        prev_start_dt=prev_start_dt,
        prev_end_dt=prev_end_dt,
    )


def pct_change(current: float | int, previous: float | int) -> Optional[float]:
    if previous is None or previous == 0:
        return None if not current else 100.0
    return round(((float(current) - float(previous)) / float(previous)) * 100.0, 1)
