# CRM Payment Processing Guide — SocialReach AI

## Payment Flow

```
Customer makes payment
        ↓
sale_record_payment view
        ↓
validate_payment_data() — rejects zero, negative, overpayment
        ↓
record_payment() service
  ├── Idempotency check
  ├── select_for_update() lock
  ├── CRMNumberSequence.next() — unique payment number
  ├── Payment.objects.create()
  ├── Recompute sale.paid_amount from DB
  ├── Update sale.status
  ├── Update invoice (if linked)
  └── CRMActivity audit
        ↓
Redirect to sale detail
```

## Payment Methods Supported

| Code | Description |
|------|-------------|
| CASH | Cash payment |
| BANK | Bank transfer |
| BKASH | bKash mobile banking |
| NAGAD | Nagad mobile banking |
| ROCKET | Rocket mobile banking |
| CARD | Credit/Debit card |
| OTHER | Any other method |

## Recording a Payment via API

```
POST /business/crm/sales/<sale_id>/record-payment/
Content-Type: application/x-www-form-urlencoded

amount=5000.00
payment_method=BKASH
transaction_reference=TXN123456
idempotency_key=uuid-here
notes=Monthly installment
```

## Payment Status

| Status | Description |
|--------|-------------|
| CONFIRMED | Active, counts toward paid_amount |
| REVERSED | Reversed, excluded from balance calculations |

## Reversal

```
POST /business/crm/payments/<payment_id>/reverse/
Auth: Business Admin only

reason=Customer requested refund
```

## Service API

```python
from apps.crm.services import record_payment, reverse_payment

# Record payment
payment = record_payment(
    sale=sale,
    amount=Decimal('5000.00'),
    payment_method='BKASH',
    transaction_ref='TXN123',
    user=request.user,
    idempotency_key='unique-uuid',
)

# Reverse payment (admin only)
reverse_payment(
    payment=payment,
    reason='Customer cancelled',
    reversed_by=request.user,
)
```

## Error Handling

All service-layer errors raise `ValueError`. Views catch them and display user-friendly messages via Django's messages framework.
