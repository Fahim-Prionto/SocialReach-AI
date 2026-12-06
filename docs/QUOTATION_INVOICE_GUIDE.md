# Quotation & Invoice Guide — SocialReach AI CRM

## Quotations

### Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `quotation_number` | CharField | Auto-generated: QT-YYYY-NNNN |
| `customer` | FK→Customer | Recipient |
| `lead` | FK→Lead | Source lead (optional) |
| `issue_date` | Date | Date of issue |
| `expiry_date` | Date | Validity expiry |
| `status` | CharField | DRAFT/SENT/ACCEPTED/REJECTED/EXPIRED |
| `total_amount` | Decimal | Computed from items |
| `discount_amount` | Decimal | Total discount |
| `tax_amount` | Decimal | Total tax |
| `terms` | TextField | Payment terms |
| `notes` | TextField | Internal notes |
| `converted_to_sale` | FK→Sale | Linked sale after conversion |

### Status Flow

```
DRAFT → SENT → ACCEPTED → (converted to Sale)
              → REJECTED
              → EXPIRED  (via daily task)
```

### Quotation Items

| Field | Description |
|-------|-------------|
| `name` / `description` | Line item description |
| `product` | Optional linked product |
| `quantity` | Units |
| `unit_price` | Price per unit |
| `discount_rate` | Line discount % |
| `tax_rate` | Tax % |
| `line_total` | Computed |

### Converting to Sale

POST to `/business/crm/quotations/<pk>/convert/`:
1. Creates a Sale with identical line items
2. Sets quotation `status = 'ACCEPTED'` and `converted_to_sale = sale`
3. Redirects to sale detail page

### PDF / Print

GET `/business/crm/quotations/<pk>/pdf/` renders a print-friendly HTML page. Use browser print → Save as PDF.

---

## Invoices

### Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `invoice_number` | CharField | Auto-generated: INV-YYYY-NNNN |
| `customer` | FK→Customer | Billed entity |
| `sale` | FK→Sale | Linked sale (optional) |
| `issue_date` | Date | Date of issue |
| `due_date` | Date | Payment deadline |
| `status` | CharField | DRAFT/SENT/PARTIALLY_PAID/PAID/OVERDUE/CANCELLED |
| `total_amount` | Decimal | Computed from items |
| `paid_amount` | Decimal | Received so far |
| `due_amount` | Decimal | Remaining |
| `terms` | TextField | Payment terms |
| `notes` | TextField | Internal notes |

### Status Flow

```
DRAFT → SENT → PARTIALLY_PAID → PAID
                              ↗
              → OVERDUE (auto via daily task when due_date < today)
              → CANCELLED
```

### Invoice Recalculation

```python
from apps.crm.services import recalculate_invoice

recalculate_invoice(invoice)
# Recomputes total, updates due_amount = total - paid_amount
# Calls invoice.update_status() to sync status
```

### Payment on Invoice

POST to `/business/crm/invoices/<pk>/record-payment/`:
- Calls `record_payment(sale=linked_sale, invoice=invoice, ...)`
- Updates both invoice and sale amounts

### Overdue Detection

The Celery task `update_overdue_invoices` runs daily and marks invoices with `due_date < today` and status `SENT` or `PARTIALLY_PAID` as `OVERDUE`.
