# Scheduling, Queue Execution & Reliability

## Queue Processing Mechanics

Campaign delivery is asynchronous and fault-tolerant, built around Celery workers and PostgreSQL concurrency controls.

---

## 1. Concurrency Control & Row Locking

When `CampaignSendingService.execute_campaign()` is triggered:
- The task fetches a batch of up to `batch_size` (default 50) recipients in `PENDING` state:
  ```python
  recipients = list(
      CampaignRecipient.objects.select_for_update(skip_locked=True)
      .filter(campaign=campaign, status=CampaignRecipient.Status.PENDING)[:batch_size]
  )
  ```
- `skip_locked=True` prevents worker contention. If multiple workers or celery threads attempt to process the same campaign, they skip rows currently locked by another worker.
- Each recipient row has its status immediately set to `SENDING` within the transaction, committing before external API calls.

---

## 2. Idempotency & Duplicate Prevention

- Every `CampaignRecipient` record holds a unique `idempotency_key` constructed from `f"{campaign.id}_{destination}_{hash}"`.
- Database-level unique constraint prevents duplicate recipient records from ever being created for the same destination within a campaign.
- Outbound API calls pass the idempotency reference where supported.

---

## 3. Celery Tasks & Beat Schedule

The system registers four dedicated tasks:

| Task Name | Schedule | Purpose |
|---|---|---|
| `apps.campaigns.tasks.execute_scheduled_campaign` | On Demand | Executes batches for a specific scheduled or active campaign. |
| `apps.campaigns.tasks.check_scheduled_campaigns` | Every 1 minute | Recovery task that scans for campaigns in `SCHEDULED` status whose `scheduled_at` timestamp has arrived, triggering execution. |
| `apps.campaigns.tasks.sync_campaign_delivery_statuses` | Every 5 minutes | Reconciles delivery and read receipts from inbound message events to campaign recipient records. |
| `apps.campaigns.tasks.dispatch_campaign_automation_event` | On Demand | Triggers matching Automation workflows on campaign lifecycle events (`CAMPAIGN_STARTED`, `CAMPAIGN_COMPLETED`, etc.). |

---

## 4. Rate Limiting & Quota Management

- **Rate Limits**: `CampaignSettings.rate_limit_per_minute` regulates dispatch speed to stay within Meta API rate guidelines.
- **Monthly Quotas**: `CampaignSettings.monthly_message_quota` limits total sends per billing cycle. When the quota is reached, new campaigns cannot be scheduled until reset.
