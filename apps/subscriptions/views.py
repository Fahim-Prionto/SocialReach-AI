"""Views for Business Subscription/Billing & Super Admin Plan Administration."""
from __future__ import annotations

import json
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required, get_current_business, super_admin_required
from apps.businesses.models import Business
from apps.subscriptions.models import (
    BillingSettings,
    BusinessSubscription,
    PaymentTransaction,
    PlanFeature,
    PlanPrice,
    SubscriptionAuditLog,
    SubscriptionInvoice,
    SubscriptionPlan,
)
from apps.subscriptions.permissions import can_manage_billing, can_view_billing
from apps.subscriptions.services import (
    SubscriptionEntitlementService,
    SubscriptionInvoiceService,
    SubscriptionLifecycleService,
)


@login_required
@business_access_required
def subscription_overview_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')
    if not can_view_billing(request, business):
        return HttpResponseForbidden("You do not have permission to view billing.")

    sub = SubscriptionEntitlementService.get_subscription(business)
    usage_items = SubscriptionEntitlementService.get_usage_summary(business)
    invoices = SubscriptionInvoice.objects.filter(business=business)[:20]
    transactions = PaymentTransaction.objects.filter(business=business).select_related('invoice')[:20]
    billing = BillingSettings.for_business(business)
    plans = SubscriptionPlan.objects.filter(is_active=True, is_public=True).prefetch_related('features', 'prices')

    return render(request, 'subscriptions/overview.html', {
        'business': business,
        'subscription': sub,
        'usage_items': usage_items,
        'invoices': invoices,
        'transactions': transactions,
        'billing': billing,
        'plans': plans,
        'can_manage': can_manage_billing(request, business),
    })


@login_required
@business_access_required
def subscription_plans_view(request):
    business = get_current_business(request)
    if not business or not can_view_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    sub = SubscriptionEntitlementService.get_subscription(business)
    plans = SubscriptionPlan.objects.filter(is_active=True, is_public=True).prefetch_related('features', 'prices')
    return render(request, 'subscriptions/plans.html', {
        'business': business,
        'subscription': sub,
        'plans': plans,
        'can_manage': can_manage_billing(request, business),
    })


@login_required
@business_access_required
@require_POST
def subscription_checkout_view(request):
    business = get_current_business(request)
    if not business or not can_manage_billing(request, business):
        return HttpResponseForbidden("Only Business Admins can manage subscriptions.")

    plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get('plan_id'), is_active=True)
    price = get_object_or_404(PlanPrice, pk=request.POST.get('price_id'), plan=plan, is_active=True)
    provider = request.POST.get('provider', 'MANUAL').strip().upper()
    coupon_code = request.POST.get('coupon_code', '').strip()
    ext_ref = request.POST.get('transaction_reference', '').strip()
    start_trial = request.POST.get('start_trial') == '1'

    try:
        if start_trial:
            SubscriptionLifecycleService.start_trial(business=business, plan=plan, actor=request.user)
            messages.success(request, f"Started {plan.trial_days}-day trial for {plan.name}.")
        else:
            res = SubscriptionLifecycleService.initiate_checkout(
                business=business,
                plan=plan,
                price=price,
                provider=provider,
                coupon_code=coupon_code,
                actor=request.user,
                external_reference=ext_ref,
                success_url=request.build_absolute_uri('/business/subscription/'),
                cancel_url=request.build_absolute_uri('/business/subscription/plans/'),
            )
            if res['activated']:
                messages.success(request, f"Activated {plan.name} plan.")
            elif res.get('redirect_url') and provider != 'MANUAL':
                return redirect(res['redirect_url'])
            else:
                messages.info(request, "Payment submitted and awaiting Super Admin verification.")
    except (ValidationError, ValueError, RuntimeError) as exc:
        messages.error(request, str(exc))
    return redirect('subscription_overview')


@login_required
@business_access_required
@require_POST
def subscription_downgrade_view(request):
    business = get_current_business(request)
    if not business or not can_manage_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get('plan_id'), is_active=True)
    try:
        SubscriptionLifecycleService.schedule_downgrade(business=business, new_plan=plan, actor=request.user)
        messages.success(request, f"Downgrade to {plan.name} scheduled for end of current billing period.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('subscription_overview')


@login_required
@business_access_required
@require_POST
def subscription_cancel_view(request):
    business = get_current_business(request)
    if not business or not can_manage_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    immediate = request.POST.get('immediate') == '1'
    reason = request.POST.get('reason', '').strip()
    try:
        SubscriptionLifecycleService.cancel_subscription(business=business, immediate=immediate, reason=reason, actor=request.user)
        messages.success(request, "Subscription cancellation recorded.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect('subscription_overview')


@login_required
@business_access_required
@require_POST
def subscription_reactivate_view(request):
    business = get_current_business(request)
    if not business or not can_manage_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    try:
        SubscriptionLifecycleService.reactivate_subscription(business=business, actor=request.user)
        messages.success(request, "Subscription reactivated.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('subscription_overview')


@login_required
@business_access_required
@require_POST
def subscription_billing_settings_view(request):
    business = get_current_business(request)
    if not business or not can_manage_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    billing = BillingSettings.for_business(business)
    billing.billing_name = request.POST.get('billing_name', billing.billing_name).strip()[:200]
    billing.billing_email = request.POST.get('billing_email', billing.billing_email).strip()
    billing.billing_address = request.POST.get('billing_address', billing.billing_address).strip()
    billing.tax_id = request.POST.get('tax_id', billing.tax_id).strip()[:80]
    billing.auto_renew = request.POST.get('auto_renew') == '1'
    billing.save()
    messages.success(request, "Billing settings updated.")
    return redirect('subscription_overview')


@login_required
@business_access_required
def subscription_invoice_pdf_view(request, invoice_id: int):
    business = get_current_business(request)
    if not business or not can_view_billing(request, business):
        return HttpResponseForbidden("Access denied.")
    invoice = get_object_or_404(SubscriptionInvoice, pk=invoice_id, business=business)
    pdf_bytes = SubscriptionInvoiceService.render_invoice_pdf(invoice)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Content-Disposition'] = f'attachment; filename="{invoice.invoice_number}.pdf"'
    return resp


@csrf_exempt
@require_POST
def subscription_webhook_view(request, provider: str):
    raw_body = request.body or b''
    try:
        payload = json.loads(raw_body.decode('utf-8') or '{}')
    except ValueError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    event_id = str(payload.get('id') or payload.get('event_id') or '')
    if not event_id:
        return JsonResponse({'error': 'Missing event_id'}, status=400)

    headers = {k: v for k, v in request.headers.items()}
    try:
        res = SubscriptionLifecycleService.process_webhook(
            provider=provider,
            event_id=event_id,
            raw_body=raw_body,
            headers=headers,
            payload=payload,
        )
        return JsonResponse(res, status=200)
    except ValidationError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)


# ── Super Admin Subscription & Billing Management ──────────────────────────────

@login_required
@super_admin_required
def superadmin_billing_view(request):
    plans = SubscriptionPlan.objects.prefetch_related('features', 'prices').all()
    subscriptions = BusinessSubscription.objects.select_related('business', 'plan', 'price').order_by('-updated_at')[:50]
    pending_payments = PaymentTransaction.objects.filter(
        status__in=[PaymentTransaction.Status.PENDING_VERIFICATION, PaymentTransaction.Status.PENDING]
    ).select_related('business', 'invoice').order_by('-created_at')
    audit_logs = SubscriptionAuditLog.objects.select_related('business', 'actor')[:40]
    return render(request, 'subscriptions/superadmin_billing.html', {
        'plans': plans,
        'subscriptions': subscriptions,
        'pending_payments': pending_payments,
        'audit_logs': audit_logs,
    })


@login_required
@super_admin_required
@require_POST
def superadmin_plan_create_view(request):
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, "Plan name is required.")
        return redirect('superadmin_billing')

    plan_type = request.POST.get('plan_type', SubscriptionPlan.PlanType.STARTER)
    currency = request.POST.get('currency', 'USD').strip().upper() or 'USD'
    monthly_amount = Decimal(request.POST.get('monthly_price', '0.00') or '0.00')
    yearly_raw = request.POST.get('yearly_price', '').strip()
    trial_days = int(request.POST.get('trial_days', '0') or '0')
    is_public = request.POST.get('is_public', '1') == '1'

    base_slug = slugify(name) or 'plan'
    slug = base_slug
    idx = 1
    while SubscriptionPlan.objects.filter(slug=slug).exists():
        slug = f"{base_slug}-{idx}"
        idx += 1

    plan = SubscriptionPlan.objects.create(
        name=name[:120],
        slug=slug,
        plan_type=plan_type,
        trial_days=trial_days,
        is_public=is_public,
        description=request.POST.get('description', '').strip(),
    )
    PlanPrice.objects.create(
        plan=plan,
        currency=currency,
        billing_interval=PlanPrice.BillingInterval.MONTHLY,
        amount=monthly_amount,
    )
    if yearly_raw:
        try:
            yearly_amount = Decimal(yearly_raw)
            PlanPrice.objects.create(
                plan=plan,
                currency=currency,
                billing_interval=PlanPrice.BillingInterval.YEARLY,
                amount=yearly_amount,
            )
        except Exception:
            pass
    messages.success(request, f"Created plan '{plan.name}'.")
    return redirect('superadmin_billing')


@login_required
@super_admin_required
@require_POST
def superadmin_plan_feature_save_view(request, plan_id: int):
    plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
    feature_key = request.POST.get('feature_key', '').strip()
    if not feature_key:
        messages.error(request, "Feature key is required.")
        return redirect('superadmin_billing')
    feature_type = request.POST.get('feature_type', PlanFeature.FeatureType.NUMERIC_QUOTA)
    label = request.POST.get('label', '').strip()
    limit_raw = request.POST.get('limit_value', '').strip()
    limit_value = int(limit_raw) if limit_raw.isdigit() else None
    is_enabled = request.POST.get('is_enabled') == '1'
    unit = request.POST.get('unit', '').strip()[:30]

    PlanFeature.objects.update_or_create(
        plan=plan,
        feature_key=feature_key[:80],
        defaults={
            'label': label[:120],
            'feature_type': feature_type,
            'limit_value': limit_value,
            'is_enabled': is_enabled,
            'unit': unit,
        },
    )
    messages.success(request, f"Saved feature '{feature_key}' on {plan.name}.")
    return redirect('superadmin_billing')


@login_required
@super_admin_required
@require_POST
def superadmin_plan_action_view(request, plan_id: int):
    plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
    action = request.POST.get('action', '').upper()
    if action == 'TOGGLE_ACTIVE':
        plan.is_active = not plan.is_active
        plan.save(update_fields=['is_active', 'updated_at'])
        messages.info(request, f"Plan '{plan.name}' is now {'Active' if plan.is_active else 'Inactive'}.")
    elif action == 'TOGGLE_PUBLIC':
        plan.is_public = not plan.is_public
        plan.save(update_fields=['is_public', 'updated_at'])
        messages.info(request, f"Plan '{plan.name}' landing visibility: {'Public' if plan.is_public else 'Hidden'}.")
    elif action == 'DELETE':
        if plan.subscriptions.exists():
            messages.error(request, f"Cannot delete '{plan.name}' because businesses are subscribed to it. Deactivate it instead.")
        else:
            name = plan.name
            plan.delete()
            messages.success(request, f"Deleted plan '{name}'.")
    return redirect('superadmin_billing')


@login_required
@super_admin_required
@require_POST
def superadmin_payment_verify_view(request, tx_id: int):
    tx = get_object_or_404(PaymentTransaction, pk=tx_id)
    decision = request.POST.get('decision', '').upper()
    notes = request.POST.get('notes', '').strip()
    try:
        if decision == 'APPROVE':
            SubscriptionLifecycleService.approve_manual_payment(transaction_obj=tx, admin_user=request.user, notes=notes)
            messages.success(request, f"Approved payment {tx.transaction_reference}.")
        elif decision == 'REJECT':
            SubscriptionLifecycleService.reject_manual_payment(transaction_obj=tx, admin_user=request.user, reason=notes or 'Rejected by Super Admin')
            messages.warning(request, f"Rejected payment {tx.transaction_reference}.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('superadmin_billing')


@login_required
@super_admin_required
@require_POST
def superadmin_subscription_action_view(request, business_id: int):
    business = get_object_or_404(Business, pk=business_id)
    action = request.POST.get('action', '').upper()
    reason = request.POST.get('reason', '').strip()
    try:
        if action == 'SUSPEND':
            SubscriptionLifecycleService.suspend_subscription(business=business, reason=reason or 'Suspended by Super Admin', actor=request.user)
            messages.warning(request, f"Suspended subscription for {business.name}.")
        elif action == 'REACTIVATE':
            SubscriptionLifecycleService.reactivate_subscription(business=business, actor=request.user)
            messages.success(request, f"Reactivated subscription for {business.name}.")
        elif action == 'GRANT_TRIAL':
            plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get('plan_id'))
            days = int(request.POST.get('days', '14') or '14')
            SubscriptionLifecycleService.start_trial(business=business, plan=plan, days=days, actor=request.user)
            messages.success(request, f"Granted {days}-day trial of {plan.name} to {business.name}.")
    except (ValidationError, ValueError) as exc:
        messages.error(request, str(exc))
    return redirect('superadmin_billing')
