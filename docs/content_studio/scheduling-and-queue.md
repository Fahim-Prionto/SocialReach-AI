# Scheduling, Queue Processing & Stalled Recovery

## PostgreSQL Atomic Claiming (`SocialPublishingService.claim_due_targets`)
`check_scheduled_posts_task` runs every minute via Celery Beat (`config/settings.py`):
- Claims due `SCHEDULED` targets using `SocialPostTarget.objects.select_for_update(of=('self',), skip_locked=True)`.
- Excludes targets with `dispatch_outcome=UNKNOWN` or non-empty `provider_post_id`.
- Transitions claimed rows to `PUBLISHING` with a unique `processing_token`, `locked_by`, `lease_expires_at` (180 seconds), and deterministic `idempotency_key`.

## Pre-Publish Safety Gates (`dispatch_claimed_target`)
Inside an atomic transaction before hitting Meta Graph API:
1. Verifies `processing_token` and `status == PUBLISHING`.
2. Guards against already-populated `provider_post_id`.
3. Re-checks parent `SocialPost.status != CANCELLED`.
4. Re-verifies `Business.is_active`, `ContentStudioSettings.is_publishing_suspended == False`, approval state, and live `SocialAccountCapabilityService.evaluate_connection()`.
5. Creates an immutable `SocialPublishingAttempt` row before releasing the DB row lock for the external HTTP request.

## Error Handling & Ambiguous Timeout Quarantine
- **Transient Errors** (`429`, `5xx`, Meta codes `1, 2, 4, 17, 32, 341, 613`): Transitioned back to `SCHEDULED` with exponential backoff (`60s * 2^(attempt-1)`) up to `max_retries`.
- **Terminal / Rejected Errors** (`400, 401, 403, 404`, invalid token/permissions/validation): Marked `FAILED` (`DO_NOT_RETRY`).
- **`MetaAmbiguousTimeoutError`**: Marked `dispatch_outcome = UNKNOWN`, `retry_decision = RECONCILE_REQUIRED`. **Never auto-retried.** Operators must verify on Meta and explicitly confirm before retrying (`retry_target(..., confirm_not_published=True)`).

## Lease Recovery (`recover_stalled_publishing_targets_task`)
Runs every 5 minutes via Celery Beat:
- Finds `PUBLISHING` targets with expired `lease_expires_at` (`< now`) **excluding `UNKNOWN`**.
- Requeues if `attempt_count < max_retries`; otherwise marks `FAILED` (`LEASE_EXPIRED_MAX_RETRIES`) and logs `SocialPostEvent(event_type='RECOVERY')`.
