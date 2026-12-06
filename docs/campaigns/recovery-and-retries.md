# Queue Recovery, Leases & Retry Architecture

## 1. PostgreSQL-Backed Processing Leases

Redis is used as a task broker, **not** as the source of truth. Every recipient claimed by a worker receives:
- `status = PROCESSING`
- `locked_at` (UTC timestamp)
- `locked_by` (worker hostname)
- `lease_expires_at` (`now + 5 minutes`)
- `processing_token` (32-char UUID hex per claim)

Workers never hold database transactions or row locks across external HTTP calls.

---

## 2. Retry Classification & Backoff

| Exception / Error | Classification | Retry Decision | Backoff |
|---|---|---|---|
| `WhatsAppAmbiguousTimeoutError` / `MetaAmbiguousTimeoutError` / `ReadTimeout` | `UNKNOWN` | `RECONCILE_REQUIRED` | Never auto-retried |
| HTTP `429`, `500`, `502`, `503`, `504`, `ConnectTimeout` | `RETRYABLE_FAILURE` | `RETRY` (up to `max_retries`) | Exponential: 5m, 10m, 20m |
| HTTP `400`, `401`, `403`, `404`, `ValueError`, Policy block | `REJECTED` | `DO_NOT_RETRY` | Terminal `FAILED` / `SKIPPED` |

---

## 3. Periodic Recovery Tasks (Celery Beat)

1. **`check_scheduled_campaigns` (every 1 min)**:
   - Locks due `SCHEDULED` campaigns and active `SENDING` campaigns with due `PENDING` retries using `select_for_update(skip_locked=True)` to prevent duplicate triggers.
2. **`recover_stalled_campaigns_task` (every 5 min)**:
   - Recovers expired `PROCESSING` leases (`lease_expires_at <= now`) back to `PENDING` (or `FAILED` if `attempt_count >= max_retries`), **strictly excluding** `dispatch_outcome == UNKNOWN` rows.
   - Repairs counter drift (`sent_count`, `delivered_count`, `read_count`, `failed_count`, `skipped_count`) from authoritative `CampaignRecipient` records.
   - Marks stalled `SENDING` campaigns with 0 remaining `PENDING`/`PROCESSING` rows as `COMPLETED`.

---

## 4. Manual & CLI Reconciliation

Run dry-run audit:
```bash
python manage.py campaign_reconcile
```

Apply auditable repairs:
```bash
python manage.py campaign_reconcile --repair
```
