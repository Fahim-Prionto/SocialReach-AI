# CRM Financial Integrity — SocialReach AI

## Overview

This document describes the financial integrity mechanisms implemented in the SocialReach AI CRM module (Step 9.1 and Step 9.1.1).

## Payment Recording

### Atomic Payment Flow

Every payment goes through `record_payment()` in `apps/crm/services.py`:

1. **Idempotency check & Intent Validation** — If `idempotency_key` is provided and a matching payment exists for the tenant, verifies intent (matches sale ID and amount). If details conflict, raises a `ValueError`. If matching, returns the original payment immediately (preventing double billing).
2. **Database-level Constraint** — Enforced by `unique_business_payment_idempotency` unique constraint on `(business, idempotency_key)` where `idempotency_key != ''`.
3. **Row lock** — `Sale.objects.select_for_update().get(pk=sale.pk)` acquires an exclusive PostgreSQL row lock.
4. **Status validation** — Cancelled sales are rejected.
5. **Amount validation** — Zero/negative amounts are rejected.
6. **Overpayment check** — Amount exceeding `sale.due_amount` is rejected.
7. **Atomic number generation** — `CRMNumberSequence.next()` uses `select_for_update` to generate a unique payment number without race conditions.
8. **Payment creation** — `Payment` record is created with `status=CONFIRMED`.
9. **Balance recomputation** — `paid_amount` and `due_amount` are recalculated from the sum of all CONFIRMED and PARTIALLY_REVERSED payments minus reversals (not from stale in-memory values).
10. **Status update** — Sale status transitions: `PENDING → PROCESSING → COMPLETED`.
11. **Invoice update** — If linked, invoice balances are recalculated atomically.
12. **Audit** — `CRMActivity` record is created.
13. **Automation Dispatch** — Dispatches `PAYMENT_RECEIVED` via `transaction.on_commit()`.

### Payment Validation Rules

| Rule | Behavior |
|------|---------|
| Zero amount | Rejected with ValueError |
| Negative amount | Rejected with ValueError |
| Amount > due_amount | Rejected with ValueError (overpayment) |
| Cancelled sale | Rejected with ValueError |
| Duplicate idempotency key (same intent) | Returns original payment |
| Duplicate idempotency key (conflicting intent) | Rejected with ValueError |
| Database uniqueness collision | Caught and resolved safely |

### Idempotency Keys

Include `idempotency_key` in payment POST requests to prevent duplicate payments:

```html
<input type="hidden" name="idempotency_key" value="{{ unique_key }}">
```

The key must be unique per payment attempt. Use a UUID generated on page load. Keys are strictly tenant-isolated.

## Payment Reversals & Audit Trail

### Immutable Reversal Architecture

Payment reversals are governed by `reverse_payment(payment, reason, reversed_by, amount=None)`:

1. Validates payment is not already fully reversed.
2. Validates non-empty audit reason.
3. Locks payment, sale, and invoice rows with `select_for_update()`.
4. Supports full and partial reversals.
5. Validates reversal amount does not exceed `payment.remaining_reversible_amount`.
6. Creates an immutable `PaymentReversal` audit record (`business`, `payment`, `sale`, `invoice`, `amount`, `reason`, `reversed_by`, `created_at`).
7. Updates payment status (`REVERSED` if fully reversed, `PARTIALLY_REVERSED` otherwise).
8. Recomputes sale and invoice balances based on net confirmed payments minus total reversals.
9. Creates audit activity log.

### Reversal Rules

| Rule | Behavior |
|------|---------|
| Already fully reversed | Rejected with ValueError |
| Amount > remaining reversible | Rejected with ValueError |
| Empty reason | Rejected with ValueError |
| Negative or zero amount | Rejected with ValueError |
| Requires admin role | View enforces `_is_admin()` check |

### Reversal Endpoint

```
POST /business/crm/payments/<pk>/reverse/
Body: reason=<reversal_reason>&amount=<optional_partial_amount>
Auth: Business Admin only
```

## Document Number Concurrency

### CRMNumberSequence

Old approach (broken): `COUNT() + 1` — creates duplicate numbers under concurrent requests.

New approach (safe): `CRMNumberSequence.next(business, prefix)` uses `select_for_update()` on a dedicated sequence table, guaranteeing uniqueness even under concurrent load.

```python
class CRMNumberSequence(models.Model):
    business = models.ForeignKey(...)
    prefix = models.CharField(max_length=20)
    last_number = models.PositiveIntegerField(default=0)

    @classmethod
    def next(cls, business, prefix) -> int:
        with transaction.atomic():
            obj, _ = cls.objects.select_for_update().get_or_create(...)
            obj.last_number += 1
            obj.save(update_fields=['last_number'])
            return obj.last_number
```

## Financial Reconciliation

### Running Reconciliation

```bash
# Dry-run (report only)
python manage.py crm_reconcile_financials --dry-run

# Specific business
python manage.py crm_reconcile_financials --business-id 42

# Repair mode (fix discrepancies)
python manage.py crm_reconcile_financials --repair
```

### What It Checks

- Item line totals match `Sale.subtotal` and `Invoice.subtotal`.
- Total calculation matches `subtotal - discount_amount + tax_amount`.
- Net payments accurately calculate: `sum(CONFIRMED + PARTIALLY_REVERSED) - sum(PaymentReversals)`.
- `due_amount` equals `total_amount - net_paid`.

### What It Does NOT Do

- Does NOT delete payment or reversal records.
- Does NOT rewrite historical accounting.
- In repair mode, only atomically fixes derived balance fields.

## Party & Business Snapshot Integrity

To guarantee historical financial auditability:
- Quotations and Invoices capture immutable snapshots of customer and business details (`customer_name_snapshot`, `customer_phone_snapshot`, `customer_email_snapshot`, `customer_address_snapshot`, `business_name_snapshot`, `business_address_snapshot`, `business_phone_snapshot`, `business_email_snapshot`).
- Subsequent edits to customer profiles or business settings do not mutate issued quotations or invoices.
- PDF generation explicitly renders snapshot data with fallbacks.

## Document Storage Security

Customer documents uploaded to the CRM are protected:
- Download requests are routed through authenticated endpoint `/business/crm/customers/<customer_pk>/documents/<doc_pk>/download/`.
- Multi-tenant boundary checks verify that both customer and document belong to the user's active business session.
- Response includes `X-Content-Type-Options: nosniff` and `Content-Disposition: attachment`.
- Direct unauthenticated URL file leakage is prevented.
