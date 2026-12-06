# Content Studio Production Hardening Checklist (Step 11.1)

This checklist defines the required configuration, security controls, and operational verification steps before enabling `apps.content_studio` in staging or production.

---

## 1. Environment Separation Matrix

| Control | Development | Staging | Production |
|---|---|---|---|
| `DEBUG` | `True` | `False` | `False` |
| `SITE_URL` / `CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL` | `http://127.0.0.1:8000` (FB multipart fallback; IG public URL blocked) | `https://staging.example.com` (valid TLS) | `https://app.example.com` (valid TLS) |
| `FIELD_ENCRYPTION_KEY` | Dev Fernet key in `.env` | Dedicated staging Fernet key | Dedicated production Fernet key (rotated/backed up in KMS/Vault) |
| `CELERY_TASK_ALWAYS_EAGER` | `True` (optional when Redis absent) | `False` | `False` |
| Meta App Mode | Development (Test Users / Roles) | Development / Test Pages | **Live** (App Review + Business Verification complete) |
| Media Storage | Local private `MEDIA_ROOT` | Private S3 / GCS or isolated volume | Private S3 / GCS (no public bucket ACLs) |

---

## 2. Meta App Configuration & App Review

- [ ] **Meta App ID & Secret**: `META_APP_ID` and `META_APP_SECRET` configured via environment variables (never committed).
- [ ] **Graph API Version**: `META_GRAPH_API_VERSION=v22.0` (verified in `docs/content_studio/meta-api-compatibility.md`).
- [ ] **Business Verification**: Completed in Meta Business Manager for Advanced Access.
- [ ] **Facebook Pages Publishing Permissions (App Review)**:
  - `pages_manage_posts`
  - `pages_read_engagement`
  - `pages_show_list`
- [ ] **Instagram Publishing Permissions (App Review)**:
  - Facebook Login path: `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`, `pages_show_list`
  - Instagram Business Login path: `instagram_business_basic`, `instagram_business_content_publish`
- [ ] **OAuth Redirect URLs**:
  - `META_OAUTH_REDIRECT_URI` -> `https://<domain>/integrations/facebook/callback/`
  - `META_INSTAGRAM_REDIRECT_URI` -> `https://<domain>/integrations/instagram/callback/`
  - All redirect URIs registered in Meta App Dashboard -> Facebook Login / Instagram Settings.

---

## 3. Token Encryption & Account Health

- [ ] `FIELD_ENCRYPTION_KEY` is a valid 32-byte URL-safe base64 Fernet key.
- [ ] `ChannelConnection` tokens are encrypted at rest via `apps/integrations/encryption.py`.
- [ ] OAuth state tokens (`OAuthState`) enforce single-use, 15-minute expiry, and user+business binding.
- [ ] Account health checks (`SocialAccountCapabilityService`) verify `CONNECTED`, `REAUTHORIZATION_REQUIRED`, `PERMISSION_MISSING`, `DISCONNECTED`, `ACCOUNT_UNAVAILABLE`, and `PUBLISHING_SUSPENDED` before scheduling or dispatch.

---

## 4. HTTPS Domain, Private Media Storage & Public Delivery Endpoint

- [ ] `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True` in staging/production.
- [ ] `MEDIA_ROOT` is **never** served directly as an open directory listing by Nginx/Caddy without authentication.
- [ ] Authenticated UI access uses `media_serve_view` (`/content-studio/media/<pk>/serve/`) with tenant check and `X-Content-Type-Options: nosniff`.
- [ ] Meta crawler media delivery uses `media_signed_deliver_view` (`/content-studio/media/deliver/<token>/`):
  - Short-lived HMAC-signed token (`MEDIA_DELIVERY_MAX_AGE_SECONDS = 900` seconds).
  - Scoped to `(asset_id, business_id, target_id)` and rejects cancelled targets or archived assets.
  - Serves `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
- [ ] **FFprobe binary**: Install `ffmpeg` / `ffprobe` on worker & web containers so video codec, duration, and resolution are strictly inspected on upload (without FFprobe, structural ISO BMFF validation still runs, and the missing binary is logged as an infrastructure limitation).

---

## 5. Media Size & Validation Limits

- [ ] Images: Max 10 MB (`MAX_IMAGE_BYTES`), max 40 MP (`MAX_IMAGE_PIXELS`), allowed formats JPEG/PNG/WEBP, Pillow `verify()` + full decode.
- [ ] Videos: Max 100 MB (`MAX_VIDEO_BYTES`), max 15 minutes (`MAX_VIDEO_DURATION_SECONDS`), allowed containers MP4/MOV.
- [ ] Nginx / Gunicorn `client_max_body_size` set to at least `110M` to match `MAX_VIDEO_BYTES`.

---

## 6. Redis, Celery Worker & Celery Beat

- [ ] Redis 7+ running with persistence (`appendonly yes`) and `REDIS_URL` / `CELERY_BROKER_URL` configured.
- [ ] Durable Celery settings active in `config/settings.py`:
  - `CELERY_TASK_ACKS_LATE = True`
  - `CELERY_TASK_REJECT_ON_WORKER_LOST = True`
  - `CELERY_WORKER_PREFETCH_MULTIPLIER = 1`
  - `CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True`
- [ ] **Celery Worker** running (`celery -A config worker -l info`).
- [ ] **Celery Beat** running (`celery -A config beat -l info`) with single-instance lock (e.g. `django-celery-beat` or dedicated Beat container):
  - `content-studio-check-scheduled` (every 1 minute)
  - `content-studio-recover-stalled` (every 5 minutes)
  - `content-studio-sync-insights` (hourly at `:15`)

---

## 7. PostgreSQL, Backups & Concurrency

- [ ] PostgreSQL 14+ with automated daily snapshots and WAL archiving.
- [ ] Row-level locking (`SELECT ... FOR UPDATE SKIP LOCKED`) verified for `claim_due_targets()` and `recover_stalled_targets()`.
- [ ] Partial unique constraints active on `SocialPostTarget` (`unique_social_target_idempotency_key`, `unique_social_target_provider_post_id`).

---

## 8. Monitoring, Rate Limits & Governance

- [ ] **Scheduled Task Monitoring**: Alert if `check_scheduled_posts_task` or `recover_stalled_publishing_targets_task` stops reporting or logs broker errors.
- [ ] **Publishing Error & UNKNOWN Outcome Monitoring**: Alert on `SocialPostEvent` with `UNKNOWN_OUTCOME` or `FAILED`; operators resolve via `target_reconcile_view` (`CONFIRM_PUBLISHED` / `CONFIRM_NOT_PUBLISHED`).
- [ ] **API Rate Limits**: Monitor Instagram `GET /{ig_id}/content_publishing_limit` (24-hour rolling quota) and Meta error codes `9`/`2207042` (quota), `4`/`2207051` (action blocked), `25`/`2207050` (account restricted).
- [ ] **Business Timezone**: Configured per business in `ContentStudioSettings.default_timezone` and `Business.timezone`, normalized to UTC before storage.
- [ ] **Super Admin Emergency Controls**: Super Admin can toggle `ContentStudioSettings.is_publishing_suspended` per business, enforced at scheduling, immediate publish, retry, and Celery dispatch gates.
