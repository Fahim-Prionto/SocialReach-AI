"""
Subscription Lifecycle, Payment Verification, Upgrade/Downgrade, Renewal & Webhook Service.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, Optional

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.subscriptions.models import (
    BusinessSubscription,
    Coupon,
    PaymentAttempt,
    PaymentTransaction,
    PaymentWebhookEvent,
    PlanPrice,
    SubscriptionAuditLog,
    SubscriptionChange,
    SubscriptionInvoice,
    SubscriptionNotification,
    SubscriptionPlan,
)
from apps.subscriptions.payment_providers import get_payment_gateway
from apps.subscriptions.services.invoice_service import SubscriptionInvoiceService


class SubscriptionLifecycleService:
    """Manages all subscription state transitions, payments, renewals, and governance."""

    GRACE_PERIOD_DAYS = 5

    @staticmethod
    def _period_delta(billing_interval: str) -> timedelta:
        if billing_interval == PlanPrice.BillingInterval.YEARLY:
            return timedelta(days=365)
        return timedelta(days=30)

    @classmethod
    @transaction.atomic
    def start_trial(cls, *, business, plan: SubscriptionPlan, days: Optional[int] = None, actor=None) -> BusinessSubscription:
        trial_days = days if days is not None else plan.trial_days
        if trial_days <= 0:
            raise ValidationError("Selected plan does not offer a free trial.")

        now = timezone.now()
        trial_end = now + timedelta(days=trial_days)
        sub, created = BusinessSubscription.objects.select_for_update().get_or_create(
            business=business,
            defaults={
                'plan': plan,
                'status': BusinessSubscription.Status.TRIALING,
                'current_period_start': now,
                'current_period_end': trial_end,
                'trial_ends_at': trial_end,
            },
        )
        if not created:
            old_plan = sub.plan
            sub.plan = plan
            sub.status = BusinessSubscription.Status.TRIALING
            sub.current_period_start = now
            sub.current_period_end = trial_end
            sub.trial_ends_at = trial_end
            sub.cancel_at_period_end = False
            sub.pending_downgrade_plan = None
            sub.save()
        else:
            old_plan = None

        SubscriptionChange.objects.create(
            business=business,
            subscription=sub,
            change_type='TRIAL_STARTED',
            from_plan=old_plan,
            to_plan=plan,
            actor=actor,
            reason=f"{trial_days}-day trial granted",
        )
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='TRIAL_STARTED',
            details={'plan': plan.slug, 'days': trial_days},
        )
        return sub

    @classmethod
    @transaction.atomic
    def initiate_checkout(
        cls,
        *,
        business,
        plan: SubscriptionPlan,
        price: PlanPrice,
        provider: str = 'MANUAL',
        coupon_code: str = '',
        actor=None,
        external_reference: str = '',
        success_url: str = '',
        cancel_url: str = '',
        idempotency_key: str = '',
    ) -> dict[str, Any]:
        """
        Creates/updates BusinessSubscription in PENDING_PAYMENT (if new), generates an invoice,
        and initiates a PaymentTransaction via the configured payment gateway.
        Never activates a paid subscription before verified payment.
        """
        if not plan.is_active or not price.is_active or price.plan_id != plan.id:
            raise ValidationError("Selected plan or price is not active.")

        coupon = None
        if coupon_code:
            coupon = Coupon.objects.filter(code__iexact=coupon_code.strip(), is_active=True).first()
            if not coupon:
                raise ValidationError(f"Invalid or inactive coupon code '{coupon_code}'.")

        now = timezone.now()
        sub = BusinessSubscription.objects.select_for_update().filter(business=business).first()
        if not sub:
            sub = BusinessSubscription.objects.create(
                business=business,
                plan=plan,
                price=price,
                status=BusinessSubscription.Status.PENDING_PAYMENT,
                billing_interval=price.billing_interval,
                current_period_start=now,
                current_period_end=now + cls._period_delta(price.billing_interval),
            )

        # Zero-amount (e.g., Free plan or 100% coupon) activates immediately
        totals = SubscriptionInvoiceService.compute_totals(price=price, coupon=coupon)
        if totals['total_amount'] <= Decimal('0.00'):
            inv = SubscriptionInvoiceService.create_invoice(
                subscription=sub,
                price=price,
                coupon=coupon,
                status=SubscriptionInvoice.Status.PAID,
            )
            cls._activate_subscription_locked(sub=sub, plan=plan, price=price, actor=actor, reason='Free / 100% discounted activation')
            return {'activated': True, 'subscription': sub, 'invoice': inv, 'transaction': None}

        inv = SubscriptionInvoiceService.create_invoice(
            subscription=sub,
            price=price,
            coupon=coupon,
            status=SubscriptionInvoice.Status.OPEN,
        )

        tx_ref = external_reference.strip() or f"TX-{business.id}-{uuid.uuid4().hex[:10].upper()}"
        gw = get_payment_gateway(provider)
        checkout = gw.create_checkout(
            transaction_reference=tx_ref,
            amount=inv.total_amount,
            currency=inv.currency,
            description=f"{plan.name} ({price.get_billing_interval_display()})",
            success_url=success_url or '/business/subscription/',
            cancel_url=cancel_url or '/business/subscription/',
            metadata={'business_id': business.id, 'invoice_id': inv.id, 'plan_id': plan.id},
        )

        tx_status = (
            PaymentTransaction.Status.PENDING_VERIFICATION
            if checkout.status == 'PENDING_VERIFICATION'
            else PaymentTransaction.Status.PENDING
        )
        tx = PaymentTransaction.objects.create(
            business=business,
            subscription=sub,
            invoice=inv,
            provider=gw.provider_name,
            transaction_reference=tx_ref,
            idempotency_key=idempotency_key[:160] if idempotency_key else '',
            amount=inv.total_amount,
            currency=inv.currency,
            status=tx_status,
            submitted_by=actor,
            raw_metadata={'target_plan_id': plan.id, 'target_price_id': price.id, **checkout.client_payload},
        )
        PaymentAttempt.objects.create(
            transaction=tx,
            attempt_number=1,
            status=tx_status,
            provider_reference=str(checkout.client_payload.get('session_id', tx_ref)),
        )
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='CHECKOUT_INITIATED',
            details={'provider': gw.provider_name, 'tx_ref': tx_ref, 'amount': str(inv.total_amount), 'currency': inv.currency},
        )
        return {
            'activated': False,
            'subscription': sub,
            'invoice': inv,
            'transaction': tx,
            'redirect_url': checkout.redirect_url,
        }

    @classmethod
    def _activate_subscription_locked(
        cls,
        *,
        sub: BusinessSubscription,
        plan: SubscriptionPlan,
        price: Optional[PlanPrice],
        actor=None,
        reason: str = 'Payment verified',
    ) -> BusinessSubscription:
        now = timezone.now()
        old_plan = sub.plan
        interval = price.billing_interval if price else sub.billing_interval
        sub.plan = plan
        if price:
            sub.price = price
            sub.billing_interval = price.billing_interval
        sub.status = BusinessSubscription.Status.ACTIVE
        sub.current_period_start = now
        sub.current_period_end = now + cls._period_delta(interval)
        sub.grace_period_ends_at = None
        sub.cancel_at_period_end = False
        sub.pending_downgrade_plan = None
        sub.save()

        SubscriptionChange.objects.create(
            business=sub.business,
            subscription=sub,
            change_type='PLAN_UPGRADED' if old_plan and old_plan.id != plan.id else 'ACTIVATED',
            from_plan=old_plan,
            to_plan=plan,
            actor=actor,
            reason=reason,
        )
        SubscriptionAuditLog.objects.create(
            business=sub.business,
            actor=actor,
            action='SUBSCRIPTION_ACTIVATED',
            details={'plan': plan.slug, 'reason': reason},
        )
        return sub

    @classmethod
    @transaction.atomic
    def approve_manual_payment(cls, *, transaction_obj: PaymentTransaction, admin_user, notes: str = '') -> PaymentTransaction:
        if not getattr(admin_user, 'is_superuser', False):
            raise ValidationError("Only an authorized Super Admin can verify manual payments.")

        tx = PaymentTransaction.objects.select_for_update(of=('self',)).select_related('subscription', 'invoice', 'business').get(pk=transaction_obj.pk)
        if tx.status == PaymentTransaction.Status.SUCCEEDED:
            return tx
        if tx.status not in (PaymentTransaction.Status.PENDING, PaymentTransaction.Status.PENDING_VERIFICATION):
            raise ValidationError(f"Transaction in '{tx.status}' state cannot be approved.")

        now = timezone.now()
        tx.status = PaymentTransaction.Status.SUCCEEDED
        tx.verified_by = admin_user
        tx.verified_at = now
        tx.raw_metadata = {**(tx.raw_metadata or {}), 'admin_notes': notes}
        tx.save()

        if tx.invoice:
            tx.invoice.status = SubscriptionInvoice.Status.PAID
            tx.invoice.paid_at = now
            tx.invoice.save(update_fields=['status', 'paid_at'])

        sub = BusinessSubscription.objects.select_for_update().get(pk=tx.subscription_id)
        target_plan_id = (tx.raw_metadata or {}).get('target_plan_id') or sub.plan_id
        target_price_id = (tx.raw_metadata or {}).get('target_price_id') or sub.price_id
        plan = SubscriptionPlan.objects.get(pk=target_plan_id)
        price = PlanPrice.objects.filter(pk=target_price_id).first() if target_price_id else sub.price
        cls._activate_subscription_locked(sub=sub, plan=plan, price=price, actor=admin_user, reason=f"Manual payment {tx.transaction_reference} approved")

        if tx.business.is_approved and not tx.business.schema_provisioned:
            from apps.businesses.schema_manager import provision_business_schema

            provision_business_schema(tx.business)

        SubscriptionAuditLog.objects.create(
            business=tx.business,
            actor=admin_user,
            action='MANUAL_PAYMENT_APPROVED',
            details={'tx_ref': tx.transaction_reference, 'amount': str(tx.amount), 'notes': notes},
        )
        return tx

    @classmethod
    @transaction.atomic
    def reject_manual_payment(cls, *, transaction_obj: PaymentTransaction, admin_user, reason: str) -> PaymentTransaction:
        if not getattr(admin_user, 'is_superuser', False):
            raise ValidationError("Only an authorized Super Admin can reject manual payments.")
        if not (reason or '').strip():
            raise ValidationError("A rejection reason is required.")

        tx = PaymentTransaction.objects.select_for_update(of=('self',)).select_related('invoice', 'business').get(pk=transaction_obj.pk)
        if tx.status == PaymentTransaction.Status.SUCCEEDED:
            raise ValidationError("Succeeded payments cannot be rejected.")
        tx.status = PaymentTransaction.Status.REJECTED
        tx.verified_by = admin_user
        tx.verified_at = timezone.now()
        tx.rejection_reason = reason.strip()
        tx.save()

        if tx.invoice and tx.invoice.status == SubscriptionInvoice.Status.OPEN:
            tx.invoice.status = SubscriptionInvoice.Status.FAILED
            tx.invoice.save(update_fields=['status'])

        SubscriptionAuditLog.objects.create(
            business=tx.business,
            actor=admin_user,
            action='MANUAL_PAYMENT_REJECTED',
            details={'tx_ref': tx.transaction_reference, 'reason': tx.rejection_reason},
        )
        return tx

    @classmethod
    @transaction.atomic
    def process_webhook(
        cls,
        *,
        provider: str,
        event_id: str,
        raw_body: bytes,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        gw = get_payment_gateway(provider)
        sig_ok = gw.verify_webhook_signature(raw_body=raw_body, headers=headers)

        try:
            ev = PaymentWebhookEvent.objects.create(
                provider=gw.provider_name,
                event_id=event_id,
                signature_valid=sig_ok,
                payload=payload,
            )
        except IntegrityError:
            return {'status': 'duplicate_ignored', 'event_id': event_id}

        if not sig_ok:
            ev.processing_error = 'Invalid webhook signature.'
            ev.save(update_fields=['processing_error'])
            raise ValidationError("Invalid webhook signature.")

        # Extract transaction reference from Stripe-style or generic payload
        data_obj = (payload.get('data') or {}).get('object') or {}
        tx_ref = data_obj.get('client_reference_id') or payload.get('transaction_reference') or ''
        tx = PaymentTransaction.objects.select_for_update().filter(transaction_reference=tx_ref).first()
        if not tx:
            ev.processing_error = f"Transaction '{tx_ref}' not found."
            ev.processed = True
            ev.processed_at = timezone.now()
            ev.save()
            return {'status': 'tx_not_found', 'event_id': event_id}

        if tx.status != PaymentTransaction.Status.SUCCEEDED:
            now = timezone.now()
            tx.status = PaymentTransaction.Status.SUCCEEDED
            tx.verified_at = now
            tx.save()
            if tx.invoice:
                tx.invoice.status = SubscriptionInvoice.Status.PAID
                tx.invoice.paid_at = now
                tx.invoice.save(update_fields=['status', 'paid_at'])
            sub = BusinessSubscription.objects.select_for_update().get(pk=tx.subscription_id)
            target_plan_id = (tx.raw_metadata or {}).get('target_plan_id') or sub.plan_id
            target_price_id = (tx.raw_metadata or {}).get('target_price_id') or sub.price_id
            plan = SubscriptionPlan.objects.get(pk=target_plan_id)
            price = PlanPrice.objects.filter(pk=target_price_id).first() if target_price_id else sub.price
            cls._activate_subscription_locked(sub=sub, plan=plan, price=price, reason=f"Webhook {gw.provider_name}:{event_id}")

        ev.processed = True
        ev.processed_at = timezone.now()
        ev.save()
        return {'status': 'processed', 'event_id': event_id, 'transaction': tx.transaction_reference}

    @classmethod
    @transaction.atomic
    def schedule_downgrade(cls, *, business, new_plan: SubscriptionPlan, actor=None) -> BusinessSubscription:
        sub = BusinessSubscription.objects.select_for_update().get(business=business)
        if sub.plan_id == new_plan.id:
            raise ValidationError("Business is already on this plan.")
        sub.pending_downgrade_plan = new_plan
        sub.save(update_fields=['pending_downgrade_plan', 'updated_at'])
        SubscriptionChange.objects.create(
            business=business,
            subscription=sub,
            change_type='DOWNGRADE_SCHEDULED',
            from_plan=sub.plan,
            to_plan=new_plan,
            actor=actor,
            reason='Scheduled for end of current billing period',
        )
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='DOWNGRADE_SCHEDULED',
            details={'from': sub.plan.slug, 'to': new_plan.slug},
        )
        return sub

    @classmethod
    @transaction.atomic
    def cancel_subscription(cls, *, business, immediate: bool = False, reason: str = '', actor=None) -> BusinessSubscription:
        sub = BusinessSubscription.objects.select_for_update().get(business=business)
        now = timezone.now()
        sub.cancelled_at = now
        if immediate:
            sub.status = BusinessSubscription.Status.CANCELLED
            sub.cancel_at_period_end = False
        else:
            sub.cancel_at_period_end = True
        sub.save()

        SubscriptionChange.objects.create(
            business=business,
            subscription=sub,
            change_type='CANCELLED',
            from_plan=sub.plan,
            actor=actor,
            reason=reason or ('Immediate cancellation' if immediate else 'Cancel at period end'),
        )
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='SUBSCRIPTION_CANCELLED',
            details={'immediate': immediate, 'reason': reason},
        )
        return sub

    @classmethod
    @transaction.atomic
    def reactivate_subscription(cls, *, business, actor=None) -> BusinessSubscription:
        sub = BusinessSubscription.objects.select_for_update().get(business=business)
        if sub.status not in (BusinessSubscription.Status.CANCELLED, BusinessSubscription.Status.PAST_DUE, BusinessSubscription.Status.SUSPENDED) and not sub.cancel_at_period_end:
            raise ValidationError("Subscription does not require reactivation.")
        sub.cancel_at_period_end = False
        if sub.status in (BusinessSubscription.Status.CANCELLED, BusinessSubscription.Status.SUSPENDED):
            sub.status = BusinessSubscription.Status.ACTIVE
        sub.save()
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='SUBSCRIPTION_REACTIVATED',
            details={'plan': sub.plan.slug},
        )
        return sub

    @classmethod
    @transaction.atomic
    def suspend_subscription(cls, *, business, reason: str, actor) -> BusinessSubscription:
        sub = BusinessSubscription.objects.select_for_update().get(business=business)
        sub.status = BusinessSubscription.Status.SUSPENDED
        sub.save(update_fields=['status', 'updated_at'])
        SubscriptionChange.objects.create(
            business=business,
            subscription=sub,
            change_type='SUSPENDED',
            from_plan=sub.plan,
            actor=actor,
            reason=reason,
        )
        SubscriptionAuditLog.objects.create(
            business=business,
            actor=actor,
            action='SUBSCRIPTION_SUSPENDED',
            details={'reason': reason},
        )
        return sub

    @classmethod
    def process_renewals_and_expirations(cls) -> dict[str, int]:
        """Durable Celery Beat sweep for trial expirations, scheduled downgrades, and grace periods."""
        now = timezone.now()
        expired_trials = 0
        moved_past_due = 0
        expired_grace = 0
        downgrades_applied = 0

        # 1. Expire finished trials
        for sub in BusinessSubscription.objects.filter(
            status=BusinessSubscription.Status.TRIALING,
            trial_ends_at__lt=now,
        ):
            sub.status = BusinessSubscription.Status.EXPIRED
            sub.save(update_fields=['status', 'updated_at'])
            expired_trials += 1

        # 2. Active subscriptions past period_end
        for sub in BusinessSubscription.objects.filter(
            status=BusinessSubscription.Status.ACTIVE,
            current_period_end__lt=now,
        ).select_related('pending_downgrade_plan'):
            if sub.cancel_at_period_end:
                sub.status = BusinessSubscription.Status.CANCELLED
                sub.save(update_fields=['status', 'updated_at'])
            elif sub.pending_downgrade_plan:
                sub.plan = sub.pending_downgrade_plan
                sub.pending_downgrade_plan = None
                sub.current_period_start = now
                sub.current_period_end = now + cls._period_delta(sub.billing_interval)
                sub.save()
                downgrades_applied += 1
            else:
                sub.status = BusinessSubscription.Status.PAST_DUE
                sub.grace_period_ends_at = now + timedelta(days=cls.GRACE_PERIOD_DAYS)
                sub.save(update_fields=['status', 'grace_period_ends_at', 'updated_at'])
                moved_past_due += 1

        # 3. Expire past_due beyond grace period
        for sub in BusinessSubscription.objects.filter(
            status=BusinessSubscription.Status.PAST_DUE,
            grace_period_ends_at__lt=now,
        ):
            sub.status = BusinessSubscription.Status.EXPIRED
            sub.save(update_fields=['status', 'updated_at'])
            expired_grace += 1

        return {
            'expired_trials': expired_trials,
            'moved_past_due': moved_past_due,
            'expired_grace': expired_grace,
            'downgrades_applied': downgrades_applied,
        }
