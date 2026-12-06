# CRM Financial Reconciliation — SocialReach AI

## Purpose

The reconciliation command detects inconsistencies between stored balance fields and actual payment records. This can occur due to bugs, manual database edits, or migration errors.

## Running Reconciliation

```bash
# Dry run (default — no changes)
python manage.py crm_reconcile_financials

# Specific business only
python manage.py crm_reconcile_financials --business-id 42

# Repair mode (fixes inconsistencies)
python manage.py crm_reconcile_financials --repair
```

## What Is Checked

| Check | Description |
|-------|-------------|
| `SALE_PAID_MISMATCH` | `Sale.paid_amount` ≠ sum of CONFIRMED payments for that sale |
| `SALE_DUE_MISMATCH` | `Sale.due_amount` ≠ `total_amount - paid_amount` |
| `INVOICE_PAID_MISMATCH` | `Invoice.paid_amount` ≠ sum of CONFIRMED payments for that invoice |

## Repair Mode

When `--repair` is used:
- Updates `paid_amount` and `due_amount` on affected Sales and Invoices
- Does NOT delete any records
- Does NOT modify Payment records
- Does NOT reverse any payments
- All repairs are logged to stdout

## Programmatic Usage

```python
from apps.crm.services import reconcile_business_financials
from apps.businesses.models import Business

biz = Business.objects.get(pk=42)
result = reconcile_business_financials(biz, repair=False)
# result = {
#   'discrepancies': [...],
#   'total': 3,
#   'repaired': False,
# }
```

## Safety Guarantees

- Dry-run is the default — no accidental data modification
- Repair mode only corrects derived fields (paid_amount, due_amount)
- Original payment records are never modified or deleted
- Financial history is preserved
- No data is exposed in command output beyond business name and document number
