# CRM Architecture — SocialReach AI

## Overview

The CRM module (`apps/crm/`) is fully integrated into the SocialReach AI Business Panel. It follows the existing multi-tenant architecture where all data is scoped by `business` (tenant).

## Module Location

```
apps/crm/
├── __init__.py
├── apps.py
├── models.py           # All CRM domain models
├── views.py            # All CRM views (function-based)
├── urls.py             # URL routing under /business/crm/
├── services.py         # Business logic layer
├── tasks.py            # Celery async tasks
├── signals.py          # Django signals
├── admin.py            # Django admin registrations
├── permissions.py      # CRM-specific permission helpers
├── forms.py            # Django forms
└── tests/
    ├── __init__.py
    ├── test_customers.py
    ├── test_leads.py
    ├── test_sales.py
    ├── test_pipeline.py
    ├── test_payments.py
    ├── test_quotations_invoices.py
    ├── test_commission_targets.py
    ├── test_followups.py
    └── test_integration.py
```

## Multi-Tenancy

Every CRM model carries a `business` ForeignKey (`apps/businesses/models.py::Business`). Every view enforces:

```python
business = _require_business(request)  # raises 404 if not in session
```

The `_require_business` helper reads `request.session['current_business_id']` and verifies the user is an active member of that business.

## URL Structure

All CRM URLs are mounted under `/business/crm/` via `config/urls.py`:

```python
path('business/crm/', include('apps.crm.urls')),
```

## Model Hierarchy

```
Business (tenant)
├── Customer
│   ├── Lead → Customer (conversion)
│   ├── Sale
│   │   ├── SaleItem
│   │   └── Payment
│   ├── Quotation
│   │   └── QuotationItem
│   ├── Invoice
│   │   └── InvoiceItem
│   ├── FollowUp
│   └── CRMActivity
├── PipelineStage
├── LeadSource
├── Product
├── Employee (wraps User via BusinessMembership)
├── SalesTarget
├── CommissionRule
└── CommissionRecord
```

## Authentication & Access Control

- All views require `@login_required`
- All views require `@business_access_required` 
- Admin-only operations check `_is_admin(request, business)`
- No CRM data can be accessed cross-business

## Service Layer

Business logic lives in `services.py`:

| Function | Purpose |
|----------|---------|
| `seed_default_crm_data` | Create default pipeline stages & lead sources |
| `convert_lead_to_customer` | Promote a lead to a customer record |
| `record_payment` | Record payment & update sale/invoice totals |
| `calculate_commission_for_sale` | Compute commission for a completed sale |
| `recalculate_sale` | Recompute sale totals from items |
| `recalculate_quotation` | Recompute quotation totals from items |
| `recalculate_invoice` | Recompute invoice totals from items |
| `generate_sale_number` | Auto-generate SAL-YYYY-NNNN |
| `generate_quotation_number` | Auto-generate QT-YYYY-NNNN |
| `generate_invoice_number` | Auto-generate INV-YYYY-NNNN |
| `generate_payment_number` | Auto-generate PAY-YYYY-NNNN |

## Async Tasks (Celery)

| Task | Schedule | Purpose |
|------|----------|---------|
| `send_followup_reminders` | Daily | Send reminder emails for due follow-ups |
| `update_overdue_invoices` | Daily | Mark overdue invoices automatically |
| `generate_monthly_targets_report` | Monthly | Summarize target achievement |

## Signals

| Signal | Model | Purpose |
|--------|-------|---------|
| `on_lead_post_save` | Lead | Trigger pipeline stage activities |
| `on_payment_post_save` | Payment | Update invoice status after payment |
