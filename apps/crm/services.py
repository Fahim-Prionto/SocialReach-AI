"""CRM Services — number generation, lead conversion, commission calculation."""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction, models as dj_models
from django.utils import timezone

from apps.crm.models import (
    CRMSettings, Customer, Lead, Sale, Invoice, Payment,
    Quotation, CommissionRule, CommissionRecord,
    LeadActivity, CRMActivity, PipelineStage, LeadSource,
)


def _get_crm_settings(business) -> CRMSettings:
    settings, _ = CRMSettings.objects.get_or_create(business=business)
    return settings


# ---------------------------------------------------------------------------
# Sequential number generators
# ---------------------------------------------------------------------------

def generate_sale_number(business) -> str:
    s = _get_crm_settings(business)
    prefix = s.sale_prefix or 'SAL'
    from apps.crm.models import CRMNumberSequence
    n = CRMNumberSequence.next(business, prefix)
    return f"{prefix}-{n:05d}"


def generate_invoice_number(business) -> str:
    s = _get_crm_settings(business)
    prefix = s.invoice_prefix or 'INV'
    from apps.crm.models import CRMNumberSequence
    n = CRMNumberSequence.next(business, prefix)
    return f"{prefix}-{n:05d}"


def generate_quotation_number(business) -> str:
    s = _get_crm_settings(business)
    prefix = s.quotation_prefix or 'QUO'
    from apps.crm.models import CRMNumberSequence
    n = CRMNumberSequence.next(business, prefix)
    return f"{prefix}-{n:05d}"


def generate_payment_number(business) -> str:
    s = _get_crm_settings(business)
    prefix = s.payment_prefix or 'PAY'
    from apps.crm.models import CRMNumberSequence
    n = CRMNumberSequence.next(business, prefix)
    return f"{prefix}-{n:05d}"


# ---------------------------------------------------------------------------
# Lead Conversion
# ---------------------------------------------------------------------------

@transaction.atomic
def convert_lead_to_customer(lead: Lead, user) -> Customer:
    """
    Safely convert a lead into a customer.
    - Reuses an existing Customer linked to the same contact/email/phone.
    - Creates a new Customer only if no match found.
    - Prevents double conversion.
    - Records conversion in LeadActivity.
    """
    if lead.is_converted and lead.customer:
        return lead.customer

    # Lock lead row to prevent concurrent conversion creating duplicate customers
    lead = Lead.objects.select_for_update().get(pk=lead.pk)
    if lead.is_converted and lead.customer:
        return lead.customer

    business = lead.business

    # 1. Try to reuse by linked contact
    customer = None
    if lead.contact and hasattr(lead.contact, 'crm_customer'):
        customer = lead.contact.crm_customer

    # 2. Try to match by email
    if customer is None and lead.email:
        customer = Customer.objects.filter(business=business, email=lead.email).first()

    # 3. Try to match by phone
    if customer is None and lead.phone_number:
        customer = Customer.objects.filter(business=business, phone_number=lead.phone_number).first()

    # 4. Create new customer
    if customer is None:
        customer = Customer.objects.create(
            business=business,
            contact=lead.contact,
            full_name=lead.contact_name or lead.title,
            phone_number=lead.phone_number,
            email=lead.email,
            company_name=lead.company_name,
            source=lead.source,
            assigned_to=lead.assigned_to,
            created_by=user,
        )

    # 5. Link lead to customer and mark converted
    lead.customer = customer
    lead.is_converted = True
    lead.converted_at = timezone.now()
    lead.converted_by = user
    lead.save(update_fields=['customer', 'is_converted', 'converted_at', 'converted_by'])

    # 6. Record activity
    LeadActivity.objects.create(
        lead=lead,
        business=business,
        activity_type=LeadActivity.ActivityType.CONVERSION,
        subject='Lead Converted to Customer',
        description=f"Lead converted to customer: {customer.full_name}",
        performed_by=user,
        activity_date=timezone.now(),
    )

    return customer


# ---------------------------------------------------------------------------
# Sale total recalculation
# ---------------------------------------------------------------------------

@transaction.atomic
def recalculate_sale(sale: Sale):
    """Recalculate sale totals from items and persist."""
    items = list(sale.items.all())
    subtotal = sum((i.line_total for i in items), Decimal('0.00'))
    total = subtotal - sale.discount_amount + sale.tax_amount
    due = max(Decimal('0.00'), total - sale.paid_amount)
    Sale.objects.filter(pk=sale.pk).update(
        subtotal=subtotal,
        total_amount=total,
        due_amount=due,
    )
    sale.refresh_from_db()


@transaction.atomic
def recalculate_quotation(quotation: Quotation):
    items = list(quotation.items.all())
    subtotal = sum((i.line_total for i in items), Decimal('0.00'))
    total = subtotal - quotation.discount_amount + quotation.tax_amount
    Quotation.objects.filter(pk=quotation.pk).update(
        subtotal=subtotal,
        total_amount=total,
    )
    quotation.refresh_from_db()
    if not quotation.customer_name_snapshot and (quotation.customer or quotation.business):
        quotation.capture_snapshot()
        quotation.save(update_fields=[
            'customer_name_snapshot', 'customer_email_snapshot',
            'customer_phone_snapshot', 'customer_address_snapshot',
            'business_name_snapshot', 'business_address_snapshot',
            'business_phone_snapshot', 'business_email_snapshot',
        ])


@transaction.atomic
def recalculate_invoice(invoice: Invoice):
    items = list(invoice.items.all())
    subtotal = sum((i.line_total for i in items), Decimal('0.00'))
    total = subtotal - invoice.discount_amount + invoice.tax_amount
    due = max(Decimal('0.00'), total - invoice.paid_amount)
    Invoice.objects.filter(pk=invoice.pk).update(
        subtotal=subtotal,
        total_amount=total,
        due_amount=due,
    )
    invoice.refresh_from_db()
    if not invoice.customer_name_snapshot and (invoice.customer or invoice.business):
        invoice.capture_snapshot()
        invoice.save(update_fields=[
            'customer_name_snapshot', 'customer_email_snapshot',
            'customer_phone_snapshot', 'customer_address_snapshot',
            'business_name_snapshot', 'business_address_snapshot',
            'business_phone_snapshot', 'business_email_snapshot',
        ])
    invoice.update_status()
    invoice.save(update_fields=['status'])


def can_edit_invoice(invoice: Invoice) -> bool:
    """Only DRAFT invoices can be freely edited."""
    return invoice.status == Invoice.Status.DRAFT


def can_cancel_invoice(invoice: Invoice) -> bool:
    """PAID and CANCELLED invoices cannot be cancelled."""
    return invoice.status not in (Invoice.Status.PAID, Invoice.Status.CANCELLED)


def validate_payment_data(amount_str: str, sale: Sale) -> Decimal:
    """Parse and validate payment amount. Raises ValueError on bad data."""
    try:
        amount = Decimal(str(amount_str)).quantize(Decimal('0.01'))
    except Exception:
        raise ValueError('Invalid payment amount.')
    if amount <= Decimal('0.00'):
        raise ValueError('Payment amount must be positive.')
    sale_due = Sale.objects.filter(pk=sale.pk).values_list('due_amount', flat=True).first()
    if amount > (sale_due if sale_due is not None else Decimal('0.00')):
        raise ValueError(
            f'Payment amount {amount} exceeds outstanding balance {sale_due}.'
        )
    return amount


# ---------------------------------------------------------------------------
# Payment recording
# ---------------------------------------------------------------------------

@transaction.atomic
def record_payment(sale: Sale, amount: Decimal, invoice: Invoice | None = None,
                   method: str = 'CASH', reference: str = '', notes: str = '',
                   recorded_by=None, payment_date=None,
                   payment_method: str | None = None,
                   transaction_ref: str | None = None, user=None,
                   idempotency_key: str = '', **kwargs) -> Payment:
    """Record payment atomically with row locking, validation, and idempotency."""
    method = payment_method or method
    reference = transaction_ref or reference
    recorded_by = user or recorded_by
    business = sale.business

    # 1. Idempotency check
    if idempotency_key:
        existing = Payment.objects.filter(
            business=business, idempotency_key=idempotency_key
        ).first()
        if existing:
            # Validate transaction intent matches
            if existing.sale_id != sale.pk or existing.amount != amount:
                raise ValueError('Idempotency key reused with conflicting transaction details.')
            if invoice and existing.invoice_id and existing.invoice_id != invoice.pk:
                raise ValueError('Idempotency key reused with conflicting transaction details.')
            return existing

    # 2. Lock sale row to prevent concurrent modifications
    sale = Sale.objects.select_for_update().get(pk=sale.pk)

    # 3. Validate sale status
    if sale.status == Sale.Status.CANCELLED:
        raise ValueError('Cannot record payment for a cancelled sale.')

    # 4. Validate amount
    try:
        amount = Decimal(str(amount)).quantize(Decimal('0.01'))
    except Exception:
        raise ValueError('Invalid payment amount.')
    if amount <= Decimal('0.00'):
        raise ValueError('Payment amount must be positive.')

    # 5. Overpayment check (use fresh locked due_amount)
    if amount > sale.due_amount:
        raise ValueError(
            f'Payment amount {amount} exceeds outstanding due {sale.due_amount}.'
        )

    # 6. Generate payment number (atomic via CRMNumberSequence)
    payment_number = generate_payment_number(business)

    # 7. Create payment record (safely handle concurrent duplicate keys)
    from django.db import IntegrityError
    try:
        payment = Payment.objects.create(
            business=business,
            payment_number=payment_number,
            customer=sale.customer,
            sale=sale,
            invoice=invoice,
            payment_date=payment_date or timezone.now().date(),
            amount=amount,
            method=method,
            transaction_reference=reference,
            notes=notes,
            status=Payment.Status.CONFIRMED,
            recorded_by=recorded_by,
            idempotency_key=idempotency_key,
        )
    except IntegrityError:
        if idempotency_key:
            existing = Payment.objects.filter(
                business=business, idempotency_key=idempotency_key
            ).first()
            if existing:
                if existing.sale_id != sale.pk or existing.amount != amount:
                    raise ValueError('Idempotency key reused with conflicting transaction details.')
                return existing
        raise

    # 8. Recompute from DB (sum of all CONFIRMED payments)
    total_paid = Payment.objects.filter(
        sale=sale, status=Payment.Status.CONFIRMED
    ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
    new_due = max(Decimal('0.00'), sale.total_amount - total_paid)
    Sale.objects.filter(pk=sale.pk).update(paid_amount=total_paid, due_amount=new_due)

    if new_due == Decimal('0.00'):
        Sale.objects.filter(pk=sale.pk).update(status=Sale.Status.COMPLETED)
    elif total_paid > Decimal('0.00') and sale.status == Sale.Status.PENDING:
        Sale.objects.filter(pk=sale.pk).update(status='PROCESSING')

    # 9. Update invoice if linked
    if invoice:
        inv_locked = Invoice.objects.select_for_update().get(pk=invoice.pk)
        if inv_locked.status != Invoice.Status.CANCELLED:
            inv_paid = Payment.objects.filter(
                invoice=inv_locked, status=Payment.Status.CONFIRMED
            ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
            inv_due = max(Decimal('0.00'), inv_locked.total_amount - inv_paid)
            Invoice.objects.filter(pk=inv_locked.pk).update(paid_amount=inv_paid, due_amount=inv_due)
            inv_locked.refresh_from_db()
            inv_locked.update_status()
            inv_locked.save(update_fields=['status'])

    # 10. Audit activity
    CRMActivity.objects.create(
        business=business,
        customer=sale.customer,
        activity_type=CRMActivity.ActivityType.PAYMENT,
        subject=f'Payment received: {amount}',
        description=f'Payment {payment_number} of {amount} via {method}.',
        performed_by=recorded_by,
    )

    return payment


# ---------------------------------------------------------------------------
# Commission calculation
# ---------------------------------------------------------------------------

@transaction.atomic
def calculate_commission_for_sale(sale: Sale, employee=None) -> CommissionRecord | None:
    """
    Calculate and create a commission record for a completed sale.
    Prevents duplicates via unique_together (employee, sale) and returns existing.
    """
    target_employee = employee or sale.salesperson
    if not target_employee:
        return None

    # Check for duplicate — return existing record if already calculated
    existing = CommissionRecord.objects.filter(employee=target_employee, sale=sale).first()
    if existing:
        return existing

    # Find applicable rule (employee-specific first, then business default)
    rule = (
        CommissionRule.objects.filter(
            business=sale.business,
            employee=target_employee,
            is_active=True,
        ).first()
        or CommissionRule.objects.filter(
            business=sale.business,
            employee=None,
            is_active=True,
        ).first()
    )

    if rule is None:
        # Fall back to CRM settings default
        crm_settings = _get_crm_settings(sale.business)
        commission_type = crm_settings.commission_type
        rate = crm_settings.default_commission_rate
    else:
        commission_type = rule.commission_type
        rate = rule.rate

    eligible_amount = sale.total_amount

    if commission_type == 'PERCENTAGE':
        commission_amount = (eligible_amount * rate / Decimal('100')).quantize(Decimal('0.01'))
    else:
        commission_amount = rate.quantize(Decimal('0.01'))

    return CommissionRecord.objects.create(
        business=sale.business,
        employee=target_employee,
        sale=sale,
        commission_type_snapshot=commission_type,
        rate_snapshot=rate,
        eligible_amount_snapshot=eligible_amount,
        commission_amount=commission_amount,
    )


# ---------------------------------------------------------------------------
# Payment reversal & reconciliation
# ---------------------------------------------------------------------------

@transaction.atomic
def reverse_payment(payment: Payment, reason: str, reversed_by=None, amount: Decimal | None = None) -> Payment:
    """Safely reverse a confirmed payment (full or partial). Updates sale and invoice balances."""
    from apps.crm.models import PaymentReversal

    # Row lock on Payment
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == Payment.Status.REVERSED:
        raise ValueError('Payment has already been fully reversed.')
    if not reason or not reason.strip():
        raise ValueError('Reversal reason is required.')

    remaining = payment.remaining_reversible_amount
    if remaining <= Decimal('0.00'):
        raise ValueError('No remaining reversible amount on this payment.')

    if amount is None:
        reversal_amount = remaining
    else:
        try:
            reversal_amount = Decimal(str(amount)).quantize(Decimal('0.01'))
        except Exception:
            raise ValueError('Invalid reversal amount.')
        if reversal_amount <= Decimal('0.00'):
            raise ValueError('Reversal amount must be positive.')
        if reversal_amount > remaining:
            raise ValueError(f'Reversal amount {reversal_amount} exceeds remaining reversible amount {remaining}.')

    sale = Sale.objects.select_for_update().get(pk=payment.sale_id)

    # Create immutable audit record
    PaymentReversal.objects.create(
        business=payment.business,
        payment=payment,
        sale=sale,
        invoice=payment.invoice,
        amount=reversal_amount,
        reason=reason.strip(),
        reversed_by=reversed_by,
    )

    # Update payment status
    payment.refresh_from_db()
    new_remaining = payment.remaining_reversible_amount
    if new_remaining == Decimal('0.00'):
        payment.status = Payment.Status.REVERSED
    else:
        payment.status = Payment.Status.PARTIALLY_REVERSED
    payment.reversal_reason = reason.strip()
    payment.reversed_by = reversed_by
    payment.reversed_at = timezone.now()
    payment.save(update_fields=['status', 'reversal_reason', 'reversed_by', 'reversed_at'])

    # Recompute sale balances from valid payments minus reversals
    total_confirmed = Payment.objects.filter(
        sale=sale, status__in=[Payment.Status.CONFIRMED, Payment.Status.PARTIALLY_REVERSED]
    ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
    total_reversals = PaymentReversal.objects.filter(sale=sale).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
    net_paid = max(Decimal('0.00'), total_confirmed - total_reversals)
    new_due = max(Decimal('0.00'), sale.total_amount - net_paid)

    if new_due == Decimal('0.00') and net_paid > Decimal('0.00'):
        new_status = Sale.Status.COMPLETED
    elif net_paid > Decimal('0.00'):
        new_status = 'PROCESSING'
    else:
        new_status = Sale.Status.PENDING

    Sale.objects.filter(pk=sale.pk).update(
        paid_amount=net_paid, due_amount=new_due, status=new_status
    )

    # Update invoice if linked
    if payment.invoice_id:
        inv = Invoice.objects.select_for_update().get(pk=payment.invoice_id)
        inv_confirmed = Payment.objects.filter(
            invoice=inv, status__in=[Payment.Status.CONFIRMED, Payment.Status.PARTIALLY_REVERSED]
        ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        inv_reversals = PaymentReversal.objects.filter(invoice=inv).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        inv_net_paid = max(Decimal('0.00'), inv_confirmed - inv_reversals)
        inv_due = max(Decimal('0.00'), inv.total_amount - inv_net_paid)
        Invoice.objects.filter(pk=inv.pk).update(paid_amount=inv_net_paid, due_amount=inv_due)
        inv.refresh_from_db()
        inv.update_status()
        inv.save(update_fields=['status'])

    # Audit
    CRMActivity.objects.create(
        business=payment.business,
        customer=payment.customer,
        activity_type=CRMActivity.ActivityType.PAYMENT,
        subject=f'Payment reversed: {payment.payment_number} ({reversal_amount})',
        description=f'Reversal of {reversal_amount} on payment {payment.payment_number}. Reason: {reason}',
        performed_by=reversed_by,
    )
    return payment


@transaction.atomic
def reconcile_business_financials(business, repair: bool = False) -> dict:
    """Verify financial consistency. Returns dict of discrepancies found."""
    from apps.crm.models import PaymentReversal
    discrepancies = []

    # Check Sales
    for sale in Sale.objects.filter(business=business).exclude(status='CANCELLED'):
        items_subtotal = sum((item.line_total for item in sale.items.all()), Decimal('0.00'))
        expected_total = items_subtotal - sale.discount_amount + sale.tax_amount
        current_sale_total = sale.total_amount
        if sale.items.exists() and abs(sale.total_amount - expected_total) > Decimal('0.01'):
            discrepancies.append({
                'type': 'SALE_TOTAL_MISMATCH',
                'id': sale.pk,
                'number': sale.sale_number,
                'stored_total': str(sale.total_amount),
                'expected_total': str(expected_total),
            })
            if repair:
                Sale.objects.filter(pk=sale.pk).update(subtotal=items_subtotal, total_amount=expected_total)
                current_sale_total = expected_total

        confirmed_paid = Payment.objects.filter(
            sale=sale, status__in=[Payment.Status.CONFIRMED, Payment.Status.PARTIALLY_REVERSED]
        ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        reversals = PaymentReversal.objects.filter(sale=sale).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        net_paid = max(Decimal('0.00'), confirmed_paid - reversals)
        expected_due = max(Decimal('0.00'), current_sale_total - net_paid)

        if abs(sale.paid_amount - net_paid) > Decimal('0.01'):
            discrepancies.append({
                'type': 'SALE_PAID_MISMATCH',
                'id': sale.pk,
                'number': sale.sale_number,
                'stored_paid': str(sale.paid_amount),
                'actual_paid': str(net_paid),
            })
            if repair:
                Sale.objects.filter(pk=sale.pk).update(paid_amount=net_paid, due_amount=expected_due)

        if abs(sale.due_amount - expected_due) > Decimal('0.01'):
            discrepancies.append({
                'type': 'SALE_DUE_MISMATCH',
                'id': sale.pk,
                'number': sale.sale_number,
                'stored_due': str(sale.due_amount),
                'expected_due': str(expected_due),
            })
            if repair:
                Sale.objects.filter(pk=sale.pk).update(due_amount=expected_due)

    # Check Invoices
    for inv in Invoice.objects.filter(business=business).exclude(status='CANCELLED'):
        items_subtotal = sum((item.line_total for item in inv.items.all()), Decimal('0.00'))
        expected_total = items_subtotal - inv.discount_amount + inv.tax_amount
        current_inv_total = inv.total_amount
        if inv.items.exists() and abs(inv.total_amount - expected_total) > Decimal('0.01'):
            discrepancies.append({
                'type': 'INVOICE_TOTAL_MISMATCH',
                'id': inv.pk,
                'number': inv.invoice_number,
                'stored_total': str(inv.total_amount),
                'expected_total': str(expected_total),
            })
            if repair:
                Invoice.objects.filter(pk=inv.pk).update(subtotal=items_subtotal, total_amount=expected_total)
                current_inv_total = expected_total

        inv_confirmed = Payment.objects.filter(
            invoice=inv, status__in=[Payment.Status.CONFIRMED, Payment.Status.PARTIALLY_REVERSED]
        ).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        inv_rev = PaymentReversal.objects.filter(invoice=inv).aggregate(s=dj_models.Sum('amount'))['s'] or Decimal('0.00')
        inv_net_paid = max(Decimal('0.00'), inv_confirmed - inv_rev)
        expected_due = max(Decimal('0.00'), current_inv_total - inv_net_paid)

        if abs(inv.paid_amount - inv_net_paid) > Decimal('0.01'):
            discrepancies.append({
                'type': 'INVOICE_PAID_MISMATCH',
                'id': inv.pk,
                'number': inv.invoice_number,
                'stored_paid': str(inv.paid_amount),
                'actual_paid': str(inv_net_paid),
            })
            if repair:
                Invoice.objects.filter(pk=inv.pk).update(paid_amount=inv_net_paid, due_amount=expected_due)

        if abs(inv.due_amount - expected_due) > Decimal('0.01'):
            discrepancies.append({
                'type': 'INVOICE_DUE_MISMATCH',
                'id': inv.pk,
                'number': inv.invoice_number,
                'stored_due': str(inv.due_amount),
                'expected_due': str(expected_due),
            })
            if repair:
                Invoice.objects.filter(pk=inv.pk).update(due_amount=expected_due)

    return {'discrepancies': discrepancies, 'total': len(discrepancies), 'repaired': repair}

    return {'discrepancies': discrepancies, 'total': len(discrepancies), 'repaired': repair}


COMMISSION_STATUS_TRANSITIONS = {
    'PENDING': ['APPROVED', 'REVERSED'],
    'APPROVED': ['PAID', 'REVERSED'],
    'PAID': ['REVERSED'],
    'REVERSED': [],
}


def transition_commission_status(record, new_status: str, performed_by) -> None:
    """Validate and apply commission status transition."""
    allowed = COMMISSION_STATUS_TRANSITIONS.get(record.status, [])
    if new_status not in allowed:
        raise ValueError(
            f'Cannot transition commission from {record.status} to {new_status}.'
        )
    if new_status == 'APPROVED' and record.employee == performed_by:
        raise ValueError('You cannot approve your own commission record.')
    record.status = new_status
    if new_status == 'APPROVED':
        record.approved_by = performed_by
        record.save(update_fields=['status', 'approved_by'])
    else:
        record.save(update_fields=['status'])


# ---------------------------------------------------------------------------
# Default data seeder (called on first business CRM access)
# ---------------------------------------------------------------------------

def seed_default_crm_data(business):
    """Create default pipeline stages and lead sources for a new business."""

    default_stages = [
        ('New', '#94a3b8', Decimal('10'), 0, False, False),
        ('Contacted', '#60a5fa', Decimal('25'), 1, False, False),
        ('Qualified', '#34d399', Decimal('50'), 2, False, False),
        ('Proposal Sent', '#a78bfa', Decimal('65'), 3, False, False),
        ('Negotiation', '#fb923c', Decimal('80'), 4, False, False),
        ('Closed Won', '#22c55e', Decimal('100'), 5, True, False),
        ('Closed Lost', '#f87171', Decimal('0'), 6, False, True),
    ]
    stages_created = 0
    for name, color, prob, order, is_won, is_lost in default_stages:
        _, created = PipelineStage.objects.get_or_create(
            business=business, name=name,
            defaults=dict(color=color, probability=prob, sort_order=order,
                          is_won=is_won, is_lost=is_lost)
        )
        if created:
            stages_created += 1

    default_sources = [
        ('Facebook', 'fa-brands fa-facebook'),
        ('Instagram', 'fa-brands fa-instagram'),
        ('WhatsApp', 'fa-brands fa-whatsapp'),
        ('Website', 'fa-solid fa-globe'),
        ('Website Form', 'fa-solid fa-wpforms'),
        ('Messenger', 'fa-brands fa-facebook-messenger'),
        ('Phone Call', 'fa-solid fa-phone'),
        ('Email', 'fa-solid fa-envelope'),
        ('Referral', 'fa-solid fa-share-nodes'),
        ('Advertisement', 'fa-solid fa-bullhorn'),
        ('Manual Entry', 'fa-solid fa-keyboard'),
        ('Other', 'fa-solid fa-ellipsis'),
    ]
    sources_created = 0
    for idx, (name, icon) in enumerate(default_sources):
        _, created = LeadSource.objects.get_or_create(
            business=business, name=name,
            defaults=dict(icon=icon, sort_order=idx)
        )
        if created:
            sources_created += 1

    # CRM Settings (get_or_create already in _get_crm_settings)
    _get_crm_settings(business)
    return {'stages_created': stages_created, 'sources_created': sources_created}
