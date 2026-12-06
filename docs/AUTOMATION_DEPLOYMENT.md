# SocialReach AI — Automation Deployment & Operations Guide

## 1. Prerequisites

Before deploying the Automation module to production, ensure the following services are running:
- **PostgreSQL 14+** (with existing tables and migrations applied)
- **Redis 6+** (for Celery broker and result backend)
- **Celery Worker** (to process asynchronous workflow execution and delay resumption)
- **Celery Beat** (optional, for periodic workflow cleanup and orphan schedule recovery)

---

## 2. Database Migrations

Apply the initial automation migration:

```bash
python manage.py migrate automation
```

This creates the tables:
- `automation_workflow`
- `automation_workflownode`
- `automation_workflowconnection`
- `automation_workflowexecution`
- `automation_workflowexecutionstep`
- `automation_workflowtriggerevent`
- `automation_workflowschedule`
- `automation_settings`

---

## 3. Celery Worker Configuration

Run Celery worker targeting the default queue:

```bash
celery -A config worker --loglevel=info -Q celery,automation -c 4
```

### Delay Resumption Task
The engine registers `resume_workflow_schedule_task` in `apps/automation/tasks.py`. Ensure that the Celery worker has access to the database connection pool.

---

## 4. Webhook Ingestion Hookup

When incoming messages arrive via WhatsApp or Meta Graph API webhooks:
1. `apps/whatsapp/views.py` and `apps/integrations/views.py` persist the incoming `Message`.
2. The webhook handler calls `WorkflowTriggerService.dispatch_message_event(message)` asynchronously.
3. This decouples webhook acknowledgement (returning 200 OK within 2 seconds to Meta) from workflow execution.
