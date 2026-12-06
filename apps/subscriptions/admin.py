from django.contrib import admin
from apps.subscriptions.models import (
    BillingSettings,
    BusinessSubscription,
    Coupon,
    CouponRedemption,
    PaymentAttempt,
    PaymentTransaction,
    PaymentWebhookEvent,
    PlanFeature,
    PlanPrice,
    SubscriptionAuditLog,
    SubscriptionChange,
    SubscriptionInvoice,
    SubscriptionInvoiceItem,
    SubscriptionNotification,
    SubscriptionPlan,
    SubscriptionUsage,
    SubscriptionUsageEvent,
)


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'plan_type', 'is_active', 'is_public', 'display_order', 'trial_days')
    list_filter = ('plan_type', 'is_active', 'is_public')


@admin.register(PlanFeature)
class PlanFeatureAdmin(admin.ModelAdmin):
    list_display = ('plan', 'feature_key', 'feature_type', 'is_enabled', 'limit_value', 'unit')
    list_filter = ('plan', 'feature_type', 'is_enabled')


@admin.register(PlanPrice)
class PlanPriceAdmin(admin.ModelAdmin):
    list_display = ('plan', 'currency', 'billing_interval', 'amount', 'tax_rate_percent', 'is_active')
    list_filter = ('currency', 'billing_interval', 'is_active')


@admin.register(BusinessSubscription)
class BusinessSubscriptionAdmin(admin.ModelAdmin):
    list_display = ('business', 'plan', 'status', 'billing_interval', 'current_period_end', 'cancel_at_period_end')
    list_filter = ('status', 'billing_interval')


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):
    list_display = ('invoice_number', 'business', 'status', 'total_amount', 'currency', 'issue_date', 'paid_at')
    list_filter = ('status', 'currency')


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ('transaction_reference', 'business', 'provider', 'amount', 'currency', 'status', 'created_at')
    list_filter = ('provider', 'status', 'currency')


admin.site.register(BillingSettings)
admin.site.register(Coupon)
admin.site.register(CouponRedemption)
admin.site.register(SubscriptionUsage)
admin.site.register(SubscriptionUsageEvent)
admin.site.register(SubscriptionInvoiceItem)
admin.site.register(PaymentAttempt)
admin.site.register(PaymentWebhookEvent)
admin.site.register(SubscriptionChange)
admin.site.register(SubscriptionAuditLog)
admin.site.register(SubscriptionNotification)
