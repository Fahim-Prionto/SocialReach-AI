# CRM Celery Tasks — SocialReach AI

## Overview

The CRM module uses periodic Celery Beat tasks and asynchronous worker tasks for background automation and notifications.

## Scheduled Tasks

| Task Name | Schedule | Purpose |
|-----------|----------|---------|
| `crm-send-followup-reminders` | Daily 8:00 AM | Send in-app notifications for due follow-ups (hardened against single-item errors) |
| `crm-mark-missed-followups` | Daily 9:00 AM | Mark past PENDING follow-ups as MISSED |
| `crm-mark-overdue-invoices` | Daily 1:00 AM | Mark past-due unpaid invoices as OVERDUE |
| `crm-generate-monthly-targets-report` | Daily 2:00 AM | Computes sales target achievements from confirmed sales and sends summary notifications |

## Celery Beat Configuration

Defined in `config/settings.py`:

```python
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    'crm-send-followup-reminders': {
        'task': 'apps.crm.tasks.send_followup_reminders',
        'schedule': crontab(hour=8, minute=0),
        'options': {'expires': 3600},
    },
    'crm-mark-missed-followups': {
        'task': 'apps.crm.tasks.mark_missed_followups',
        'schedule': crontab(hour=9, minute=0),
        'options': {'expires': 3600},
    },
    'crm-mark-overdue-invoices': {
        'task': 'apps.crm.tasks.mark_overdue_invoices',
        'schedule': crontab(hour=1, minute=0),
        'options': {'expires': 3600},
    },
    'crm-generate-monthly-targets-report': {
        'task': 'apps.crm.tasks.generate_monthly_targets_report',
        'schedule': crontab(hour=2, minute=0),
        'options': {'expires': 3600},
    },
}
```

## Asynchronous Event Dispatching

`dispatch_crm_automation_event` asynchronously bridges CRM events (`CUSTOMER_CREATED`, `LEAD_CREATED`, `LEAD_STAGE_CHANGED`, `SALE_COMPLETED`, `PAYMENT_RECEIVED`) into the SocialReach AI visual automation workflow engine:
- Dispatched via `transaction.on_commit()` to prevent phantom events on rollback.
- Falls back to synchronous execution if `CELERY_TASK_ALWAYS_EAGER` is active or if Celery broker is temporarily unreachable.
- Matches workflow triggers across both standard system triggers and custom CRM triggers.

## Production Deployment

Start workers and beat scheduler:

```bash
# Worker
celery -A config worker -l info -Q default,crm

# Beat scheduler
celery -A config beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
```

## Idempotency

All CRM periodic tasks are idempotent:

- `send_followup_reminders` — `reminder_sent=True` flag prevents duplicate notifications
- `mark_missed_followups` — `.update()` only targets PENDING follow-ups with past dates
- `mark_overdue_invoices` — `.update()` only targets ISSUED/PARTIALLY_PAID invoices

Running any task twice produces the same final state.

## CRM Event Dispatch Task

`dispatch_crm_automation_event` is triggered by CRM signals and fires matching automation workflows.

Dispatched for:
- `LEAD_CREATED` — when a new lead is created
- `PAYMENT_RECEIVED` — when a payment is recorded

The task looks up active, non-template workflows for the business and executes matching ones via the existing WorkflowExecutionEngine.
