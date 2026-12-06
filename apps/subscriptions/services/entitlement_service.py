"""
Central Subscription Entitlement & Idempotent Usage Metering Service.
Single source of truth for feature flags, numeric resource quotas, storage quotas,
and monthly usage limits across all SocialReach AI modules.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.subscriptions.models import (
    BusinessSubscription,
    PlanFeature,
    SubscriptionAuditLog,
    SubscriptionNotification,
    SubscriptionUsage,
    SubscriptionUsageEvent,
)


@dataclass(frozen=True)
class EntitlementCheck:
    allowed: bool
    feature_key: str
    limit_value: Optional[int]
    used_value: int
    remaining: Optional[int]
    reason: str = ''


class SubscriptionEntitlementService:
    """Enforces plan entitlements and meters usage atomically without race conditions."""

    @staticmethod
    def get_subscription(business) -> Optional[BusinessSubscription]:
        if not business:
            return None
        return (
            BusinessSubscription.objects.select_related('plan', 'price')
            .filter(business=business)
            .first()
        )

    @staticmethod
    def _current_period_bounds(sub: Optional[BusinessSubscription]) -> tuple[date, date]:
        now = timezone.now()
        if sub and sub.current_period_start and sub.current_period_end:
            return sub.current_period_start.date(), sub.current_period_end.date()
        start = now.date().replace(day=1)
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1, day=1)
        else:
            end = start.replace(month=start.month + 1, day=1)
        return start, end

    @classmethod
    def get_feature_spec(cls, business, feature_key: str) -> Optional[dict[str, Any]]:
        sub = cls.get_subscription(business)
        if not sub:
            return None

        # Check enterprise custom overrides first
        custom = (sub.custom_entitlements or {}).get(feature_key)
        if isinstance(custom, dict):
            return {
                'is_enabled': bool(custom.get('is_enabled', True)),
                'limit_value': custom.get('limit_value'),
                'feature_type': custom.get('feature_type', PlanFeature.FeatureType.NUMERIC_QUOTA),
                'unit': custom.get('unit', ''),
                'sub': sub,
            }

        pf = PlanFeature.objects.filter(plan=sub.plan, feature_key=feature_key).first()
        if not pf:
            return None
        return {
            'is_enabled': pf.is_enabled,
            'limit_value': pf.limit_value,
            'feature_type': pf.feature_type,
            'unit': pf.unit,
            'sub': sub,
        }

    @classmethod
    def check_entitlement(
        cls,
        business,
        feature_key: str,
        current_count: Optional[int] = None,
        requested_delta: int = 1,
    ) -> EntitlementCheck:
        """
        Evaluates whether *business* can use *feature_key*.
        If no BusinessSubscription exists yet, allows gracefully so legacy/unassigned
        workspaces are not broken before a plan is assigned.
        """
        sub = cls.get_subscription(business)
        if not sub:
            return EntitlementCheck(
                allowed=True,
                feature_key=feature_key,
                limit_value=None,
                used_value=current_count or 0,
                remaining=None,
            )

        if not sub.is_entitled:
            return EntitlementCheck(
                allowed=False,
                feature_key=feature_key,
                limit_value=0,
                used_value=current_count or 0,
                remaining=0,
                reason=f"Subscription is {sub.get_status_display()}. Please renew or reactivate your plan.",
            )

        spec = cls.get_feature_spec(business, feature_key)
        if not spec:
            return EntitlementCheck(
                allowed=True,
                feature_key=feature_key,
                limit_value=None,
                used_value=current_count or 0,
                remaining=None,
            )

        if not spec['is_enabled']:
            return EntitlementCheck(
                allowed=False,
                feature_key=feature_key,
                limit_value=0,
                used_value=current_count or 0,
                remaining=0,
                reason=f"Feature '{feature_key}' is not included in the {sub.plan.name} plan.",
            )

        limit_val = spec['limit_value']
        if limit_val is None:
            return EntitlementCheck(
                allowed=True,
                feature_key=feature_key,
                limit_value=None,
                used_value=current_count or 0,
                remaining=None,
            )

        if current_count is not None:
            used = int(current_count)
        else:
            p_start, _ = cls._current_period_bounds(sub)
            usage = SubscriptionUsage.objects.filter(
                business=business, feature_key=feature_key, period_start=p_start
            ).first()
            used = usage.quantity_used if usage else 0

        remaining = max(0, int(limit_val) - used)
        if used + requested_delta > int(limit_val):
            return EntitlementCheck(
                allowed=False,
                feature_key=feature_key,
                limit_value=int(limit_val),
                used_value=used,
                remaining=remaining,
                reason=f"Quota exceeded for '{feature_key}' ({used}/{limit_val}). Upgrade your plan for higher limits.",
            )
        return EntitlementCheck(
            allowed=True,
            feature_key=feature_key,
            limit_value=int(limit_val),
            used_value=used,
            remaining=remaining,
        )

    @classmethod
    @transaction.atomic
    def consume_usage(
        cls,
        *,
        business,
        feature_key: str,
        quantity: int = 1,
        idempotency_key: str = '',
        source_module: str = '',
        metadata: Optional[dict[str, Any]] = None,
        enforce_limit: bool = True,
    ) -> EntitlementCheck:
        """
        Atomically meters usage with row-level locking and idempotency_key deduplication.
        Prevents Celery retries from double-counting and prevents concurrent requests from exceeding quota.
        """
        if quantity <= 0:
            raise ValidationError("Usage quantity must be positive.")

        sub = (
            BusinessSubscription.objects.select_for_update(of=('self',))
            .select_related('plan')
            .filter(business=business)
            .first()
        )
        if not sub:
            return EntitlementCheck(True, feature_key, None, 0, None)

        if idempotency_key:
            try:
                with transaction.atomic():
                    SubscriptionUsageEvent.objects.create(
                        business=business,
                        feature_key=feature_key,
                        idempotency_key=idempotency_key[:160],
                        quantity=quantity,
                        source_module=source_module[:60],
                        metadata=metadata or {},
                    )
            except IntegrityError:
                # Duplicate event — already counted
                return cls.check_entitlement(business, feature_key, requested_delta=0)

        p_start, p_end = cls._current_period_bounds(sub)
        usage, _ = SubscriptionUsage.objects.select_for_update().get_or_create(
            business=business,
            feature_key=feature_key,
            period_start=p_start,
            defaults={
                'subscription': sub,
                'period_end': p_end,
                'quantity_used': 0,
            },
        )

        if enforce_limit:
            check = cls.check_entitlement(business, feature_key, current_count=usage.quantity_used, requested_delta=quantity)
            if not check.allowed:
                raise ValidationError(check.reason)

        usage.quantity_used += quantity
        usage.save(update_fields=['quantity_used', 'updated_at'])

        # Check 80% / 100% threshold alert
        spec = cls.get_feature_spec(business, feature_key)
        if spec and spec['limit_value']:
            lim = int(spec['limit_value'])
            if lim > 0 and usage.quantity_used >= int(lim * 0.8):
                level = 'QUOTA_EXCEEDED' if usage.quantity_used >= lim else 'QUOTA_THRESHOLD_80'
                ref_key = f"{level}:{feature_key}:{p_start.isoformat()}"
                SubscriptionNotification.objects.get_or_create(
                    business=business,
                    reference_key=ref_key,
                    defaults={'notification_type': level},
                )

        return cls.check_entitlement(business, feature_key, current_count=usage.quantity_used, requested_delta=0)

    @classmethod
    @transaction.atomic
    def adjust_usage(cls, *, business, feature_key: str, delta: int, reason: str, actor) -> SubscriptionUsage:
        sub = cls.get_subscription(business)
        if not sub:
            raise ValidationError("Business has no subscription.")
        p_start, p_end = cls._current_period_bounds(sub)
        usage, _ = SubscriptionUsage.objects.select_for_update().get_or_create(
            business=business,
            feature_key=feature_key,
            period_start=p_start,
            defaults={'subscription': sub, 'period_end': p_end, 'quantity_used': 0},
        )
        usage.quantity_used = max(0, usage.quantity_used + int(delta))
        usage.save(update_fields=['quantity_used', 'updated_at'])
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='USAGE_ADJUSTED',
            details={'feature_key': feature_key, 'delta': delta, 'new_quantity': usage.quantity_used, 'reason': reason},
        )
        return usage

    @classmethod
    def get_usage_summary(cls, business) -> list[dict[str, Any]]:
        sub = cls.get_subscription(business)
        if not sub:
            return []
        p_start, _ = cls._current_period_bounds(sub)
        usages = {
            u.feature_key: u.quantity_used
            for u in SubscriptionUsage.objects.filter(business=business, period_start=p_start)
        }
        items = []
        for pf in sub.plan.features.all():
            used = usages.get(pf.feature_key, 0)
            pct = round((used / pf.limit_value) * 100.0, 1) if pf.limit_value and pf.limit_value > 0 else None
            items.append({
                'feature_key': pf.feature_key,
                'label': pf.label or pf.feature_key.replace('_', ' ').title(),
                'feature_type': pf.feature_type,
                'is_enabled': pf.is_enabled,
                'limit_value': pf.limit_value,
                'used': used,
                'unit': pf.unit,
                'percent': min(100.0, pct) if pct is not None else None,
            })
        return items
