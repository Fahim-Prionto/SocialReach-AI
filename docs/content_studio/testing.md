# Content Studio Testing Guide

## Test Suite Structure (`apps/content_studio/tests/`)
- `test_models_and_accounts.py`: Model constraints, category slug uniqueness, Facebook/Instagram publishing capability checks (messaging-only vs publish-ready, Personal vs Business/Creator IG, disconnected/missing tokens).
- `test_media_and_composer.py`: Upload validation (Pillow PNG/JPEG/WEBP, MP4 `ftyp`, SVG/HTML/EXE rejection, MIME spoofing), private media serving tenant isolation, unused vs referenced deletion guard, IG vs FB validation, edit version bump & approval invalidation.
- `test_approval_and_permissions.py`: Separation of duties, approval gate before scheduling/publishing, reject/request-changes flows, RBAC view checks across roles, cross-tenant 404 isolation, `on_commit` automation signal triggers.
- `test_facebook_and_instagram_publishing.py`: Mocked Meta Graph API tests for FB (`TEXT`, `LINK`, `CAROUSEL`, first comment, `retry_on_timeout=False`) and IG (two-step container creation, status polling, `media_publish` with `retry_on_timeout=False`, mixed carousel, public HTTPS media requirement).
- `test_scheduling_and_recovery.py`: Timezone scheduling (`Asia/Dhaka` -> UTC), published reschedule lock, pre-publish cancellation, ambiguous timeout `UNKNOWN` quarantine & recovery exclusion, transient rate-limit exponential retry & lease recovery, Super Admin suspension, mocked AI caption/hashtag generation, and local vs Meta analytics separation.
- `test_views_and_concurrency.py`: End-to-end UI view rendering, composer form flow, drag-drop calendar reschedule API, Campaign draft copy, Super Admin oversight toggle, and PostgreSQL `TransactionTestCase` multi-threaded `claim_due_targets` concurrency test.

## Note on Mocked External Dependencies
Meta Graph API (`MetaBaseClient.request`), OpenAI provider calls (`AIEngine.get_provider_for_business`), and sleep intervals are mocked in unit/integration tests unless live test credentials are provided.

## Running Tests
```powershell
.venv\Scripts\python.exe manage.py test apps.content_studio -v 2
```
