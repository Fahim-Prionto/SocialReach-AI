# Sales Management — SocialReach AI CRM

## Sale Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `sale_number` | CharField | Auto-generated: SAL-YYYY-NNNN |
| `customer` | FK→Customer | Buyer |
| `lead` | FK→Lead | Source lead (optional) |
| `salesperson` | FK→Employee | Responsible employee |
| `sale_date` | Date | Date of sale |
| `total_amount` | Decimal | Total (computed from items) |
| `discount_amount` | Decimal | Total discount |
| `tax_amount` | Decimal | Total tax |
| `paid_amount` | Decimal | Amount received |
| `due_amount` | Decimal | Remaining balance |
| `status` | CharField | PENDING/PROCESSING/COMPLETED/CANCELLED |
| `payment_method` | CharField | CASH/BANK/BKASH/NAGAD/ROCKET/CARD/OTHER |
| `notes` | TextField | Internal notes |
| `created_by` | FK→User | User who created the record |

## SaleItem Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `sale` | FK→Sale | Parent sale |
| `product` | FK→Product | Product/service (optional) |
| `name` | CharField | Description |
| `quantity` | Decimal | Units sold |
| `unit_price` | Decimal | Price per unit |
| `discount_rate` | Decimal | Line discount % |
| `tax_rate` | Decimal | Line tax % |
| `line_total` | Decimal | Computed total |

## Sale Status Flow

```
PENDING → PROCESSING (partial payment received)
        → COMPLETED  (fully paid)
        → CANCELLED
```

Status transitions are enforced in the service layer:

```python
# After each payment:
if new_due == 0:
    sale.status = 'COMPLETED'
elif new_paid > 0 and sale.status == 'PENDING':
    sale.status = 'PROCESSING'
```

## Payment Recording

```python
from apps.crm.services import record_payment

payment = record_payment(
    sale=sale,
    amount=Decimal('5000.00'),
    payment_method='BKASH',
    transaction_ref='TRX-123',
    user=request.user,
)
```

Supported payment methods: CASH, BANK, BKASH, NAGAD, ROCKET, CARD, OTHER

## Sale Total Recalculation

```python
from apps.crm.services import recalculate_sale

recalculate_sale(sale)
# Recomputes: subtotal, discount, tax, total_amount
# Updates: due_amount = total_amount - paid_amount
```

Call this after adding/editing/removing SaleItems.

## Commission on Sale Completion

When a sale reaches COMPLETED status, `calculate_commission_for_sale` is auto-triggered:

1. Find the active CommissionRule for the sale's salesperson
2. Apply rule (flat amount or percentage of sale value)
3. Create CommissionRecord

## Sale Number Format

`SAL-{YYYY}-{4-digit-sequence}` — e.g., SAL-2026-0042

Sequence resets per business (not globally).
