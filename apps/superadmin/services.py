"""
Super Admin Platform Operations, Health Monitoring, Audit & Support Access Services.
"""
from __future__ import annotations

import csv
from decimal import Decimal
from io import StringIO
from typing import Any, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Count, Sum
from django.utils import timezone

from apps.ai_assistant.models import AIUsageLog
from apps.audit_logs.models import PlatformAuditLog
from apps.businesses.models import Business
from apps.campaigns.models import Campaign
from apps.content_studio.models import SocialPostTarget
from apps.integrations.models import ChannelConnection
from apps.subscriptions.models import BusinessSubscription, PaymentTransaction, PlanPrice
from apps.superadmin.models import PlatformSettings, SupportAccessSession
from apps.unified_inbox.models import WebhookEvent

User = get_user_model()

SENSITIVE_KEYS = {'password', 'token', 'access_token', 'refresh_token', 'secret', 'api_key', 'secret_key'}


def _sanitize_audit_dict(data: Optional[dict]) -> dict:
    if not data:
        return {}
    clean = {}
    for k, v in data.items():
        if any(s in str(k).lower() for s in SENSITIVE_KEYS):
            clean[k] = '[REDACTED]'
        else:
            clean[k] = v
    return clean


class PlatformAuditService:
    """Writes immutable, secret-redacted PlatformAuditLog entries."""

    @classmethod
    def log(
        cls,
        *,
        actor=None,
        action: str,
        target_type: str = '',
        target_id: Any = '',
        business=None,
        previous_value: Optional[dict] = None,
        new_value: Optional[dict] = None,
        reason: str = '',
        ip_address: Optional[str] = None,
    ) -> PlatformAuditLog:
        return PlatformAuditLog.objects.create(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id != '' else '',
            business=business,
            previous_value=_sanitize_audit_dict(previous_value),
            new_value=_sanitize_audit_dict(new_value),
            reason=reason,
            ip_address=ip_address,
        )


class PlatformOperationsService:
    """Centralized SaaS operations, MRR/ARR calculation, user governance, and health monitoring."""

    @classmethod
    def get_overview_metrics(cls) -> dict[str, Any]:
        active_subs = BusinessSubscription.objects.filter(
            status=BusinessSubscription.Status.ACTIVE
        ).select_related('price')

        mrr = Decimal('0.00')
        for sub in active_subs:
            if sub.price and sub.price.amount:
                if sub.price.billing_interval == PlanPrice.BillingInterval.YEARLY:
                    mrr += (sub.price.amount / Decimal('12')).quantize(Decimal('0.01'))
                else:
                    mrr += sub.price.amount

        arr = (mrr * Decimal('12')).quantize(Decimal('0.01'))
        total_collected = PaymentTransaction.objects.filter(
            status=PaymentTransaction.Status.SUCCEEDED
        ).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')

        return {
            'total_users': User.objects.count(),
            'active_users': User.objects.filter(is_active=True).count(),
            'total_businesses': Business.objects.count(),
            'active_businesses': Business.objects.filter(status=Business.Status.APPROVED, is_active=True).count(),
            'pending_businesses': Business.objects.filter(status=Business.Status.PENDING).count(),
            'suspended_businesses': Business.objects.filter(status=Business.Status.SUSPENDED).count(),
            'active_subscriptions': active_subs.count(),
            'trial_subscriptions': BusinessSubscription.objects.filter(status=BusinessSubscription.Status.TRIALING).count(),
            'past_due_subscriptions': BusinessSubscription.objects.filter(status=BusinessSubscription.Status.PAST_DUE).count(),
            'expired_subscriptions': BusinessSubscription.objects.filter(status=BusinessSubscription.Status.EXPIRED).count(),
            'mrr': mrr,
            'arr': arr,
            'total_collected_payments': total_collected,
            'failed_payments': PaymentTransaction.objects.filter(status__in=[PaymentTransaction.Status.FAILED, PaymentTransaction.Status.REJECTED]).count(),
            'pending_manual_payments': PaymentTransaction.objects.filter(status=PaymentTransaction.Status.PENDING_VERIFICATION).count(),
        }

    @classmethod
    def get_system_health(cls) -> dict[str, Any]:
        # PostgreSQL check
        db_ok = False
        db_error = ''
        try:
            with connection.cursor() as cur:
                cur.execute('SELECT 1')
                db_ok = True
        except Exception as exc:
            db_error = str(exc)

        # Redis check (never fabricated)
        redis_ok = False
        redis_error = ''
        try:
            import redis
            url = getattr(settings, 'CELERY_BROKER_URL', 'redis://127.0.0.1:6379/0')
            r = redis.Redis.from_url(url, socket_connect_timeout=1)
            redis_ok = bool(r.ping())
        except Exception as exc:
            redis_error = str(exc)

        from apps.businesses.schema_manager import iter_provisioned_businesses

        failed_social_targets = 0
        unknown_social_targets = 0
        failed_campaigns = 0
        failed_ai_calls = 0

        for _biz in iter_provisioned_businesses():
            try:
                failed_social_targets += SocialPostTarget.objects.filter(status=SocialPostTarget.TargetStatus.FAILED).count()
                unknown_social_targets += SocialPostTarget.objects.filter(dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN).count()
                failed_campaigns += Campaign.objects.filter(status=Campaign.Status.FAILED).count()
                failed_ai_calls += AIUsageLog.objects.filter(success=False).count()
            except Exception:
                continue

        return {
            'postgresql': {'ok': db_ok, 'error': db_error},
            'redis': {'ok': redis_ok, 'error': redis_error},
            'failed_webhooks': WebhookEvent.objects.filter(processing_status=WebhookEvent.Status.FAILED).count(),
            'failed_social_targets': failed_social_targets,
            'unknown_social_targets': unknown_social_targets,
            'failed_campaigns': failed_campaigns,
            'failed_ai_calls': failed_ai_calls,
            'error_connections': ChannelConnection.objects.filter(status=ChannelConnection.Status.ERROR).count(),
        }

    @classmethod
    def deactivate_user(cls, *, admin_user, target_user, reason: str, ip_address: Optional[str] = None):
        if admin_user.id == target_user.id:
            raise ValidationError("Super Admin cannot deactivate their own account.")
        if target_user.is_superuser and User.objects.filter(is_superuser=True, is_active=True).count() <= 1:
            raise ValidationError("Cannot deactivate the last active Super Admin.")
        if not (reason or '').strip():
            raise ValidationError("A reason is required to deactivate a user.")

        prev = {'is_active': target_user.is_active}
        target_user.is_active = False
        target_user.save(update_fields=['is_active'])
        PlatformAuditService.log(
            actor=admin_user,
            action='USER_DEACTIVATED',
            target_type='User',
            target_id=target_user.id,
            previous_value=prev,
            new_value={'is_active': False},
            reason=reason.strip(),
            ip_address=ip_address,
        )

    @classmethod
    def reactivate_user(cls, *, admin_user, target_user, reason: str = '', ip_address: Optional[str] = None):
        prev = {'is_active': target_user.is_active}
        target_user.is_active = True
        target_user.save(update_fields=['is_active'])
        PlatformAuditService.log(
            actor=admin_user,
            action='USER_REACTIVATED',
            target_type='User',
            target_id=target_user.id,
            previous_value=prev,
            new_value={'is_active': True},
            reason=reason.strip(),
            ip_address=ip_address,
        )

    @classmethod
    def start_support_session(cls, *, admin_user, business: Business, reason: str, ip_address: Optional[str] = None) -> SupportAccessSession:
        if not (reason or '').strip():
            raise ValidationError("An explicit reason is required for support access.")
        sess = SupportAccessSession.objects.create(
            admin_user=admin_user,
            business=business,
            reason=reason.strip(),
            read_only=True,
            is_active=True,
        )
        PlatformAuditService.log(
            actor=admin_user,
            action='SUPPORT_ACCESS_STARTED',
            target_type='Business',
            target_id=business.id,
            business=business,
            reason=reason.strip(),
            ip_address=ip_address,
        )
        return sess

    @classmethod
    def end_support_session(cls, *, session: SupportAccessSession, admin_user, ip_address: Optional[str] = None) -> SupportAccessSession:
        session.is_active = False
        session.ended_at = timezone.now()
        session.save(update_fields=['is_active', 'ended_at'])
        PlatformAuditService.log(
            actor=admin_user,
            action='SUPPORT_ACCESS_ENDED',
            target_type='SupportAccessSession',
            target_id=session.id,
            business=session.business,
            ip_address=ip_address,
        )
        return session

    @classmethod
    def export_report_csv(cls, report_type: str) -> str:
        buf = StringIO()
        writer = csv.writer(buf)
        rt = (report_type or 'businesses').lower()

        if rt == 'subscriptions':
            writer.writerow(['Business', 'Plan', 'Status', 'Interval', 'Period End'])
            for s in BusinessSubscription.objects.select_related('business', 'plan').order_by('-created_at'):
                writer.writerow([s.business.name, s.plan.name, s.status, s.billing_interval, s.current_period_end or ''])
        elif rt == 'payments':
            writer.writerow(['Reference', 'Business', 'Provider', 'Amount', 'Currency', 'Status', 'Created'])
            for tx in PaymentTransaction.objects.select_related('business').order_by('-created_at'):
                writer.writerow([tx.transaction_reference, tx.business.name, tx.provider, str(tx.amount), tx.currency, tx.status, tx.created_at.isoformat()])
        else:
            writer.writerow(['ID', 'Name', 'Owner', 'Status', 'Active', 'Created'])
            for b in Business.objects.select_related('owner').order_by('-created_at'):
                writer.writerow([b.id, b.name, b.owner.email if b.owner else '', b.status, b.is_active, b.created_at.isoformat()])

        return buf.getvalue()
