"""
SaaS Subscription, Billing, Entitlement, Usage Metering & Payment Models
for SocialReach AI.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class SubscriptionPlan(models.Model):
    """Configurable SaaS subscription tier (never hardcoded in business logic)."""

    class PlanType(models.TextChoices):
        FREE = 'FREE', _('Free')
        STARTER = 'STARTER', _('Starter')
        PROFESSIONAL = 'PROFESSIONAL', _('Professional')
        ENTERPRISE = 'ENTERPRISE', _('Enterprise')

    name = models.CharField(_('plan name'), max_length=120)
    slug = models.SlugField(_('slug'), max_length=120, unique=True)
    description = models.TextField(_('description'), blank=True)
    plan_type = models.CharField(
        _('plan type'),
        max_length=25,
        choices=PlanType.choices,
        default=PlanType.STARTER,
    )
    is_active = models.BooleanField(_('active'), default=True, db_index=True)
    is_public = models.BooleanField(_('publicly visible'), default=True)
    display_order = models.PositiveIntegerField(_('display order'), default=0)
    trial_days = models.PositiveIntegerField(_('trial days'), default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']
        verbose_name = _('subscription plan')
        verbose_name_plural = _('subscription plans')

    def __str__(self) -> str:
        return f"{self.name} ({self.plan_type})"


class PlanFeature(models.Model):
    """Per-plan configurable feature flag or numeric/monthly/storage quota."""

    class FeatureType(models.TextChoices):
        BOOLEAN = 'BOOLEAN', _('Boolean Feature')
        NUMERIC_QUOTA = 'NUMERIC_QUOTA', _('Numeric Resource Quota')
        STORAGE_MB = 'STORAGE_MB', _('Storage Quota (MB)')
        MONTHLY_USAGE = 'MONTHLY_USAGE', _('Monthly Usage Limit')

    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.CASCADE,
        related_name='features',
    )
    feature_key = models.CharField(_('feature key'), max_length=80, db_index=True)
    label = models.CharField(_('display label'), max_length=120, blank=True)
    feature_type = models.CharField(
        _('feature type'),
        max_length=20,
        choices=FeatureType.choices,
        default=FeatureType.NUMERIC_QUOTA,
    )
    is_enabled = models.BooleanField(_('enabled'), default=True)
    limit_value = models.BigIntegerField(
        _('limit value'),
        null=True,
        blank=True,
        help_text=_('Null means unlimited when enabled.'),
    )
    unit = models.CharField(_('unit'), max_length=30, blank=True)

    class Meta:
        ordering = ['feature_key']
        constraints = [
            models.UniqueConstraint(
                fields=['plan', 'feature_key'],
                name='unique_plan_feature_key',
            ),
        ]
        verbose_name = _('plan feature')
        verbose_name_plural = _('plan features')

    def __str__(self) -> str:
        return f"{self.plan.slug}:{self.feature_key}={self.limit_value if self.limit_value is not None else self.is_enabled}"


class PlanPrice(models.Model):
    """Configurable multi-currency Decimal pricing per plan and billing interval."""

    class BillingInterval(models.TextChoices):
        MONTHLY = 'MONTHLY', _('Monthly')
        YEARLY = 'YEARLY', _('Yearly')

    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.CASCADE,
        related_name='prices',
    )
    currency = models.CharField(_('currency'), max_length=10, default='USD')
    billing_interval = models.CharField(
        _('billing interval'),
        max_length=15,
        choices=BillingInterval.choices,
        default=BillingInterval.MONTHLY,
    )
    amount = models.DecimalField(_('price amount'), max_digits=12, decimal_places=2)
    tax_rate_percent = models.DecimalField(
        _('tax rate (%)'),
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    is_active = models.BooleanField(_('active'), default=True, db_index=True)
    effective_date = models.DateField(_('effective date'), default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['plan__display_order', 'currency', 'billing_interval']
        verbose_name = _('plan price')
        verbose_name_plural = _('plan prices')

    def __str__(self) -> str:
        return f"{self.plan.name} {self.amount} {self.currency}/{self.billing_interval}"


class BillingSettings(models.Model):
    """Business billing profile & preferences."""

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='billing_settings',
    )
    billing_name = models.CharField(_('billing name'), max_length=200, blank=True)
    billing_email = models.EmailField(_('billing email'), blank=True)
    billing_address = models.TextField(_('billing address'), blank=True)
    tax_id = models.CharField(_('tax / VAT ID'), max_length=80, blank=True)
    preferred_currency = models.CharField(_('preferred currency'), max_length=10, default='USD')
    auto_renew = models.BooleanField(_('auto renew'), default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"BillingSettings({self.business.name})"

    @classmethod
    def for_business(cls, business) -> 'BillingSettings':
        obj, _ = cls.objects.get_or_create(
            business=business,
            defaults={
                'billing_name': business.name,
                'billing_email': getattr(business, 'notification_email', '') or '',
            },
        )
        return obj


class Coupon(models.Model):
    """Discount coupon managed by Super Admin."""

    class DiscountType(models.TextChoices):
        PERCENT = 'PERCENT', _('Percentage')
        FIXED = 'FIXED', _('Fixed Amount')

    code = models.CharField(_('coupon code'), max_length=50, unique=True)
    description = models.CharField(_('description'), max_length=255, blank=True)
    discount_type = models.CharField(
        max_length=15,
        choices=DiscountType.choices,
        default=DiscountType.PERCENT,
    )
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, blank=True)
    max_redemptions = models.PositiveIntegerField(null=True, blank=True)
    times_redeemed = models.PositiveIntegerField(default=0)
    valid_from = models.DateTimeField(default=timezone.now)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.code


class BusinessSubscription(models.Model):
    """Single source of truth for a business's active SaaS subscription & lifecycle."""

    class Status(models.TextChoices):
        TRIALING = 'TRIALING', _('Trialing')
        ACTIVE = 'ACTIVE', _('Active')
        PAST_DUE = 'PAST_DUE', _('Past Due')
        SUSPENDED = 'SUSPENDED', _('Suspended')
        CANCELLED = 'CANCELLED', _('Cancelled')
        EXPIRED = 'EXPIRED', _('Expired')
        PENDING_PAYMENT = 'PENDING_PAYMENT', _('Pending Payment')

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='subscription',
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions',
    )
    price = models.ForeignKey(
        PlanPrice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='subscriptions',
    )
    status = models.CharField(
        _('status'),
        max_length=25,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        db_index=True,
    )
    billing_interval = models.CharField(
        max_length=15,
        choices=PlanPrice.BillingInterval.choices,
        default=PlanPrice.BillingInterval.MONTHLY,
    )
    current_period_start = models.DateTimeField(default=timezone.now)
    current_period_end = models.DateTimeField(null=True, blank=True, db_index=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True, db_index=True)
    grace_period_ends_at = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    pending_downgrade_plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pending_downgrades',
    )
    custom_entitlements = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'current_period_end']),
        ]
        verbose_name = _('business subscription')
        verbose_name_plural = _('business subscriptions')

    def __str__(self) -> str:
        return f"{self.business.name} — {self.plan.name} ({self.status})"

    @property
    def is_entitled(self) -> bool:
        return self.status in (self.Status.TRIALING, self.Status.ACTIVE, self.Status.PAST_DUE)


class SubscriptionUsage(models.Model):
    """Per-business, per-period metered usage counter."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='subscription_usages',
    )
    subscription = models.ForeignKey(
        BusinessSubscription,
        on_delete=models.CASCADE,
        related_name='usage_records',
    )
    feature_key = models.CharField(max_length=80, db_index=True)
    period_start = models.DateField(db_index=True)
    period_end = models.DateField()
    quantity_used = models.BigIntegerField(default=0)
    unit = models.CharField(max_length=30, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'feature_key', 'period_start'],
                name='unique_subscription_usage_per_period',
            ),
        ]
        verbose_name = _('subscription usage')
        verbose_name_plural = _('subscription usages')


class SubscriptionUsageEvent(models.Model):
    """Idempotent usage event log preventing double-counting on retries."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='subscription_usage_events',
    )
    feature_key = models.CharField(max_length=80, db_index=True)
    idempotency_key = models.CharField(max_length=160)
    quantity = models.BigIntegerField(default=1)
    source_module = models.CharField(max_length=60, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'idempotency_key'],
                name='unique_subscription_usage_event_idempotency',
            ),
        ]


class SubscriptionInvoice(models.Model):
    """Immutable historical billing invoice snapshot."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        OPEN = 'OPEN', _('Open')
        PAID = 'PAID', _('Paid')
        VOID = 'VOID', _('Void')
        FAILED = 'FAILED', _('Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='subscription_invoices',
    )
    subscription = models.ForeignKey(
        BusinessSubscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices',
    )
    invoice_number = models.CharField(max_length=60, unique=True, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    currency = models.CharField(max_length=10, default='USD')
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    # Immutable billing snapshots
    plan_name_snapshot = models.CharField(max_length=120, blank=True)
    billing_name_snapshot = models.CharField(max_length=200, blank=True)
    billing_email_snapshot = models.EmailField(blank=True)
    billing_address_snapshot = models.TextField(blank=True)

    issue_date = models.DateField(default=timezone.now)
    due_date = models.DateField(default=timezone.now)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status']),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_number} ({self.total_amount} {self.currency} - {self.status})"


class SubscriptionInvoiceItem(models.Model):
    invoice = models.ForeignKey(
        SubscriptionInvoice,
        on_delete=models.CASCADE,
        related_name='items',
    )
    description = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)


class CouponRedemption(models.Model):
    coupon = models.ForeignKey(Coupon, on_delete=models.PROTECT, related_name='redemptions')
    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='coupon_redemptions')
    subscription = models.ForeignKey(BusinessSubscription, on_delete=models.SET_NULL, null=True, blank=True)
    invoice = models.ForeignKey(SubscriptionInvoice, on_delete=models.SET_NULL, null=True, blank=True)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    redeemed_at = models.DateTimeField(auto_now_add=True)


class PaymentTransaction(models.Model):
    """Immutable-history payment transaction across automated or manual gateways."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        PENDING_VERIFICATION = 'PENDING_VERIFICATION', _('Pending Admin Verification')
        SUCCEEDED = 'SUCCEEDED', _('Succeeded')
        FAILED = 'FAILED', _('Failed')
        REFUNDED = 'REFUNDED', _('Refunded')
        REJECTED = 'REJECTED', _('Rejected')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='payment_transactions',
    )
    subscription = models.ForeignKey(
        BusinessSubscription,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
    )
    invoice = models.ForeignKey(
        SubscriptionInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transactions',
    )
    provider = models.CharField(max_length=40, default='MANUAL', db_index=True)
    transaction_reference = models.CharField(max_length=160, unique=True, db_index=True)
    idempotency_key = models.CharField(max_length=160, blank=True, db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=10, default='USD')
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PENDING, db_index=True)

    # Manual verification fields
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='submitted_subscription_payments',
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='verified_subscription_payments',
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    raw_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_subscription_payment_idempotency',
            ),
        ]

    def __str__(self) -> str:
        return f"{self.transaction_reference} ({self.amount} {self.currency} - {self.status})"


class PaymentAttempt(models.Model):
    transaction = models.ForeignKey(PaymentTransaction, on_delete=models.CASCADE, related_name='attempts')
    attempt_number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=30)
    provider_reference = models.CharField(max_length=255, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class PaymentWebhookEvent(models.Model):
    """Idempotent webhook store for payment gateway callbacks."""

    provider = models.CharField(max_length=40, db_index=True)
    event_id = models.CharField(max_length=200)
    signature_valid = models.BooleanField(default=False)
    payload = models.JSONField(default=dict, blank=True)
    processed = models.BooleanField(default=False, db_index=True)
    processing_error = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'event_id'],
                name='unique_payment_webhook_event',
            ),
        ]


class SubscriptionChange(models.Model):
    """Records lifecycle changes, upgrades, downgrades, renewals, and suspensions."""

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='subscription_changes')
    subscription = models.ForeignKey(BusinessSubscription, on_delete=models.CASCADE, related_name='changes')
    change_type = models.CharField(max_length=40, db_index=True)
    from_plan = models.ForeignKey(SubscriptionPlan, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    to_plan = models.ForeignKey(SubscriptionPlan, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class SubscriptionAuditLog(models.Model):
    """Immutable audit log for all billing & administrative actions."""

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='subscription_audit_logs')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=60, db_index=True)
    details = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']


class SubscriptionNotification(models.Model):
    """Deduplicated record of billing & quota notifications sent to a business."""

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='subscription_notifications')
    notification_type = models.CharField(max_length=50, db_index=True)
    reference_key = models.CharField(max_length=160)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'reference_key'],
                name='unique_subscription_notification_ref',
            ),
        ]
