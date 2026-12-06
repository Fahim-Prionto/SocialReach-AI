# Campaign Management Production Deployment Checklist

## Pre-Deployment Verification
- [ ] Apply all migrations (`python manage.py migrate --check`)
- [ ] Confirm PostgreSQL backend is active (`select_for_update(skip_locked=True)` & partial `UniqueConstraint` indexes present)
- [ ] Ensure `FIELD_ENCRYPTION_KEY`, `META_APP_ID`, `META_APP_SECRET`, and `META_WEBHOOK_VERIFY_TOKEN` are configured in `.env`
- [ ] Start Redis broker and verify Celery Worker + Celery Beat are running:
  - `campaigns-check-scheduled` (every 1 minute)
  - `campaigns-sync-delivery` (every 5 minutes)
  - `campaigns-recover-stalled` (every 5 minutes)
- [ ] Confirm Meta WhatsApp templates are created & approved in Meta Business Manager before scheduling outbound WA campaigns outside 24h windows
- [ ] Configure `MEDIA_ROOT` behind authenticated app views (avoid exposing private `campaigns/attachments/` directly via unauthenticated static Nginx rules)

## Monitoring & Operations
- Monitor `CampaignDispatchAttempt` where `outcome = 'UNKNOWN'` (`retry_decision = 'RECONCILE_REQUIRED'`)
- Schedule/run `python manage.py campaign_reconcile` to audit counter consistency and stale worker leases
- Review `CampaignSuppressionAuditLog` for compliance & opt-out governance audits

## Incident Recovery Runbook
1. **Stuck Worker / Redis Restart**: Run `python manage.py campaign_reconcile --repair` or wait <= 5 minutes for `recover_stalled_campaigns_task` to reclaim expired `PROCESSING` leases.
2. **Emergency Stop**: Cancel active campaign from Campaign Detail UI (cancels `PENDING` rows immediately; in-flight rows halt at next checkpoint while preserving provider history).
3. **Ambiguous Provider Timeouts**: Inspect `CampaignDispatchAttempt` with `outcome = 'UNKNOWN'` and cross-check `external_message_id` / Meta Business Suite logs before manually resolving recipient status.
