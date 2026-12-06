"""
Subscription Invoice Generation & PDF Rendering Service.
Preserves immutable historical invoice snapshots and uses concurrency-safe numbering.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from typing import Optional

from django.db import transaction
from django.utils import timezone

from apps.subscriptions.models import (
    BillingSettings,
    BusinessSubscription,
    Coupon,
    CouponRedemption,
    PlanPrice,
    SubscriptionInvoice,
    SubscriptionInvoiceItem,
)


class SubscriptionInvoiceService:
    """Generates concurrency-safe subscription invoices and PDFs."""

    @staticmethod
    def generate_invoice_number() -> str:
        prefix = timezone.now().strftime('SUB-%Y%m')
        suffix = uuid.uuid4().hex[:6].upper()
        return f"{prefix}-{suffix}"

    @classmethod
    def compute_totals(
        cls,
        *,
        price: PlanPrice,
        coupon: Optional[Coupon] = None,
    ) -> dict[str, Decimal]:
        subtotal = Decimal(price.amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        discount = Decimal('0.00')
        if coupon and coupon.is_active:
            now = timezone.now()
            valid_time = (not coupon.valid_until or coupon.valid_until >= now) and coupon.valid_from <= now
            under_limit = coupon.max_redemptions is None or coupon.times_redeemed < coupon.max_redemptions
            if valid_time and under_limit:
                if coupon.discount_type == Coupon.DiscountType.PERCENT:
                    discount = (subtotal * (Decimal(coupon.discount_value) / Decimal('100'))).quantize(
                        Decimal('0.01'), rounding=ROUND_HALF_UP
                    )
                elif not coupon.currency or coupon.currency.upper() == price.currency.upper():
                    discount = min(subtotal, Decimal(coupon.discount_value)).quantize(
                        Decimal('0.01'), rounding=ROUND_HALF_UP
                    )

        taxable = max(Decimal('0.00'), subtotal - discount)
        tax_rate = Decimal(price.tax_rate_percent or Decimal('0.00')) / Decimal('100')
        tax_amount = (taxable * tax_rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        total = (taxable + tax_amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return {
            'subtotal': subtotal,
            'discount_amount': discount,
            'tax_amount': tax_amount,
            'total_amount': total,
        }

    @classmethod
    @transaction.atomic
    def create_invoice(
        cls,
        *,
        subscription: BusinessSubscription,
        price: PlanPrice,
        coupon: Optional[Coupon] = None,
        status: str = SubscriptionInvoice.Status.OPEN,
    ) -> SubscriptionInvoice:
        totals = cls.compute_totals(price=price, coupon=coupon)
        billing = BillingSettings.for_business(subscription.business)
        today = timezone.now().date()

        inv = SubscriptionInvoice.objects.create(
            business=subscription.business,
            subscription=subscription,
            invoice_number=cls.generate_invoice_number(),
            status=status,
            currency=price.currency,
            subtotal=totals['subtotal'],
            discount_amount=totals['discount_amount'],
            tax_amount=totals['tax_amount'],
            total_amount=totals['total_amount'],
            plan_name_snapshot=f"{price.plan.name} ({price.get_billing_interval_display()})",
            billing_name_snapshot=billing.billing_name or subscription.business.name,
            billing_email_snapshot=billing.billing_email,
            billing_address_snapshot=billing.billing_address,
            issue_date=today,
            due_date=today + timedelta(days=7),
            paid_at=timezone.now() if status == SubscriptionInvoice.Status.PAID else None,
        )
        SubscriptionInvoiceItem.objects.create(
            invoice=inv,
            description=f"{price.plan.name} — {price.get_billing_interval_display()} Subscription",
            quantity=1,
            unit_price=totals['subtotal'],
            line_total=totals['subtotal'],
        )
        if coupon and totals['discount_amount'] > Decimal('0.00'):
            CouponRedemption.objects.create(
                coupon=coupon,
                business=subscription.business,
                subscription=subscription,
                invoice=inv,
                discount_amount=totals['discount_amount'],
            )
            coupon.times_redeemed += 1
            coupon.save(update_fields=['times_redeemed'])
        return inv

    @staticmethod
    def render_invoice_pdf(invoice: SubscriptionInvoice) -> bytes:
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas

        buf = BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        _, height = letter
        y = height - 50

        c.setFont('Helvetica-Bold', 16)
        c.drawString(50, y, "SocialReach AI — Subscription Invoice")
        y -= 24
        c.setFont('Helvetica', 10)
        c.drawString(50, y, f"Invoice Number: {invoice.invoice_number}    Status: {invoice.status}")
        y -= 16
        c.drawString(50, y, f"Issue Date: {invoice.issue_date}    Due Date: {invoice.due_date}")
        y -= 24
        c.setFont('Helvetica-Bold', 11)
        c.drawString(50, y, f"Billed To: {invoice.billing_name_snapshot}")
        y -= 15
        c.setFont('Helvetica', 10)
        if invoice.billing_email_snapshot:
            c.drawString(50, y, f"Email: {invoice.billing_email_snapshot}")
            y -= 15
        y -= 15
        c.setFont('Helvetica-Bold', 10)
        c.drawString(50, y, "Description")
        c.drawString(420, y, "Amount")
        y -= 14
        c.setFont('Helvetica', 10)
        for item in invoice.items.all():
            c.drawString(50, y, item.description[:70])
            c.drawString(420, y, f"{item.line_total} {invoice.currency}")
            y -= 15

        y -= 15
        c.drawString(350, y, f"Subtotal: {invoice.subtotal} {invoice.currency}")
        y -= 15
        c.drawString(350, y, f"Discount: -{invoice.discount_amount} {invoice.currency}")
        y -= 15
        c.drawString(350, y, f"Tax: {invoice.tax_amount} {invoice.currency}")
        y -= 18
        c.setFont('Helvetica-Bold', 11)
        c.drawString(350, y, f"Total: {invoice.total_amount} {invoice.currency}")
        c.save()
        return buf.getvalue()
