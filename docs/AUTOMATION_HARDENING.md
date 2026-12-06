# SocialReach AI — Step 8.1: Automation Engine Reliability, Security & Production Hardening Guide

## 1. Overview & Objectives

Step 8.1 hardens the SocialReach AI Intelligent Automation Workflow Builder into a rock-solid, production-ready system capable of serving multi-tenant workloads at scale with zero race conditions, strict compliance with Meta messaging policies, reliable delayed execution across server reboots, and tenant quota guarantees.

The hardening scope covers 12 critical operational pillars:
1. **Human handover race-condition protection**
2. **PostgreSQL-backed schedule recovery**
3. **Celery worker restart and failure recovery**
4. **Workflow version snapshots**
5. **Duplicate trigger and outbound message prevention**
6. **Concurrent execution protection**
7. **Messaging-policy enforcement (24-hour customer care window & STOP opt-out)**
8. **Workflow cancellation and pause behavior**
9. **Execution log privacy and retention**
10. **Subscription quota concurrency protection**
11. **Comprehensive automated test coverage (33 automation tests)**
12. **Production monitoring runbooks & Celery Beat scheduling**

---

## 2. Architectural Pillars

### 2.1 Human Handover Race-Condition Protection
- **Vulnerability**: In high-velocity chats, a human representative might take over a thread while an automated workflow is mid-flight or right before a delayed message fires.
- **Protection**:
  - The `WorkflowExecutionEngine` performs a targeted, thread-safe database check (`_is_human_active()`) before traversing **every messaging node**.
  - `MessagingNodeHandler` verifies `conversation.ai_state.mode != HUMAN_ACTIVE` and checks whether human staff are assigned.
  - If a human agent is active, the outbound message is **immediately aborted**, execution transitions to `CANCELLED`, and audit logs record `SKIPPED_HUMAN_ACTIVE`.

### 2.2 PostgreSQL-Backed Schedule Recovery & Worker Restart Resilience
- **Vulnerability**: If Celery workers restart, crash, or lose connection to Redis, delayed continuations (`WorkflowSchedule`) scheduled with an `eta` can become orphaned.
- **Protection**:
  - `WorkflowSchedule` records delay continuations in PostgreSQL with `scheduled_for`, `status='PENDING'`, and concurrency locks (`locked_at`, `locked_by`).
  - Workers claim tasks using `select_for_update(nowait=True)` to prevent race conditions when Celery redelivers tasks.
  - **Celery Beat Recovery**: Periodic task `recover_orphaned_schedules_task` scans PostgreSQL every 2 minutes for past-due `PENDING` schedules that were never claimed and re-dispatches them.

### 2.3 Stall Detection (Crashed Worker Recovery)
- **Vulnerability**: If a worker process abruptly dies (OOM kill, host reboot, unhandled segfault) during a workflow run, the `WorkflowExecution` remains stuck in `RUNNING` forever.
- **Protection**:
  - Periodic task `recover_stalled_executions_task` runs every 5 minutes.
  - Any execution remaining in `RUNNING` status longer than `AutomationSettings.max_execution_timeout_seconds` (default: 300s) is transitioned to `FAILED` with error: `Execution timed out: worker likely crashed or restarted.`

### 2.4 Workflow Version Snapshots & Immutability
- **Vulnerability**: If a business administrator modifies a workflow definition graph while an execution is running or waiting in a 24-hour delay, downstream nodes could execute against modified or missing nodes.
- **Protection**:
  - The new `WorkflowVersion` model stores immutable historical snapshots of workflow graphs.
  - Every `WorkflowExecution` captures a frozen copy of `workflow_definition` in `workflow_version_snapshot` upon instantiation.
  - Graph traversal navigates the frozen snapshot, ensuring 100% reproducible and isolated execution.

### 2.5 Duplicate Trigger & Outbound Message Prevention
- **Trigger Deduplication**: Incoming events generate an SHA-256 idempotency key. Rapid re-deliveries return the existing execution immediately.
- **Outbound Message Deduplication**: `MessagingNodeHandler` inspects the conversation history for identical text content sent within a **15-second deduplication window**, skipping duplicates with status `SKIPPED_DUPLICATE`.

### 2.6 Messaging-Policy Enforcement
- **Meta / WhatsApp 24-Hour Customer Care Window**: Meta strictly prohibits free-form automated messages more than 24 hours after the customer's last inbound message. `MessagingNodeHandler` calculates elapsed time from the latest inbound message; if > 24h, the message is blocked with `BLOCKED_24H_EXPIRED`.
- **Opt-Out (STOP / UNSUBSCRIBE) Keyword Enforcement**: If a contact is tagged `OPT_OUT` or `DND`, outbound automated messages are skipped with `SKIPPED_OPT_OUT`.

### 2.7 Workflow Cancellation & Pause Cascading
- When a workflow is paused via `workflow.pause()`:
  - All `PENDING` schedules for this workflow are updated to `CANCELLED`.
  - All `WAITING` executions are marked `CANCELLED`.
  - No ghost delayed messages will ever be dispatched.
- Admins can manually cancel running executions via `WorkflowExecutionEngine.cancel_execution(execution, user)`.

### 2.8 Execution Log Retention & Privacy
- Sensitive credentials, auth tokens, passwords, and API keys are redacted from execution contexts.
- `AutomationSettings.log_retention_days` controls retention (default: 30 days).
- Daily Celery beat task `prune_execution_logs_task` and CLI command `python manage.py prune_automation_logs` clean up historical records automatically.

### 2.9 Subscription Quota Concurrency Protection
- `WorkflowExecutionEngine` uses PostgreSQL `select_for_update()` on `AutomationSettings` when evaluating concurrent runs.
- Prevents race conditions where two simultaneous webhooks bypass tenant tier concurrency limits.

---

## 3. Celery Beat Configuration

Add the following schedule entries to your `config/settings.py` or Celery Beat configuration:

```python
CELERY_BEAT_SCHEDULE = {
    # Recover crashed workers / stalled executions every 5 minutes
    'automation-recover-stalls': {
        'task': 'apps.automation.tasks.recover_stalled_executions_task',
        'schedule': 300.0,
    },
    # Recover orphaned PostgreSQL delay schedules every 2 minutes
    'automation-recover-orphans': {
        'task': 'apps.automation.tasks.recover_orphaned_schedules_task',
        'schedule': 120.0,
    },
    # Prune old execution logs daily at 02:00 UTC
    'automation-prune-logs': {
        'task': 'apps.automation.tasks.prune_execution_logs_task',
        'schedule': 86400.0,
    },
}
```

---

## 4. Maintenance Commands

```bash
# Preview execution log pruning without deleting
python manage.py prune_automation_logs --dry-run

# Run execution log pruning with custom retention override (e.g. 14 days)
python manage.py prune_automation_logs --days 14
```
