# CRM Deployment Guide — SocialReach AI

## Prerequisites

- Python 3.12+
- PostgreSQL 14+
- Redis 7+ (for Celery)
- Django 4.2+

## Environment Variables

Ensure these are set in your `.env`:

```env
DATABASE_URL=postgres://user:password@host:5432/dbname
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=<long-random-string>
DEBUG=False
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
```

## Migrations

Apply all migrations including CRM:

```bash
python manage.py migrate
```

Verify CRM migrations are applied:

```bash
python manage.py showmigrations crm
```

Expected output:
```
crm
 [X] 0001_initial_crm_models
 [X] 0002_add_commission_target_fields
```

## Celery Setup

The CRM module uses these periodic tasks (configure in `CELERY_BEAT_SCHEDULE`):

```python
CELERY_BEAT_SCHEDULE = {
    'send-followup-reminders': {
        'task': 'apps.crm.tasks.send_followup_reminders',
        'schedule': crontab(hour=8, minute=0),  # 8 AM daily
    },
    'update-overdue-invoices': {
        'task': 'apps.crm.tasks.update_overdue_invoices',
        'schedule': crontab(hour=1, minute=0),  # 1 AM daily
    },
    'generate-monthly-targets-report': {
        'task': 'apps.crm.tasks.generate_monthly_targets_report',
        'schedule': crontab(hour=0, minute=0, day_of_month=1),  # 1st of month
    },
}
```

Start Celery workers:

```bash
celery -A config worker -l info
celery -A config beat -l info
```

## Static Files

```bash
python manage.py collectstatic --noinput
```

## Running Tests

```bash
python manage.py test apps.crm --noinput
```

Expected: `Ran 30 tests in ~35s — OK`

Regression suite:

```bash
python manage.py test apps.automation apps.ai_assistant apps.knowledge_base apps.crm --noinput
```

## System Check

```bash
python manage.py check
```

Should report: `System check identified no issues (0 silenced).`

## Initial Data Seeding

The first time a business accesses the CRM, default pipeline stages and lead sources are auto-seeded via `seed_default_crm_data`. No manual seeding is required.

To seed manually:

```python
from apps.crm.services import seed_default_crm_data
from apps.businesses.models import Business

for biz in Business.objects.filter(status='APPROVED'):
    seed_default_crm_data(biz)
```

## Troubleshooting

| Issue | Solution |
|-------|---------|
| `OperationalError: relation "crm_*" does not exist` | Run `python manage.py migrate` |
| CRM sidebar not visible | Check `base_dashboard.html` includes CRM nav block |
| Follow-up emails not sending | Ensure Celery worker is running and `EMAIL_*` settings are configured |
| Commission not calculated | Ensure `CommissionRule.is_active = True` for the employee |
| 404 on CRM URLs | Verify `config/urls.py` includes `path('business/crm/', include('apps.crm.urls'))` |
