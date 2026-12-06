# Content Studio Architecture

## Separation from Campaigns (`apps.campaigns`)
`apps.content_studio` manages scheduled **organic social publishing** to connected Facebook Pages and Instagram Professional accounts (`SocialPost`, `SocialPostTarget`). It remains architecturally independent from `apps.campaigns` (private 1:1 bulk messaging to opted-in contacts), while providing a safe **"Copy to Campaign Draft"** helper that creates an unscheduled `Campaign` in `DRAFT` status without bypassing campaign consent or suppression lists.

## Data Model (`apps/content_studio/models.py`)
1. **`ContentStudioSettings`**: Per-business governance (`require_approval`, `require_separation_of_duties`, `default_timezone`, `is_publishing_suspended`, `suspended_by`, `suspended_at`, `suspension_reason`).
2. **`SocialContentCategory`**: Business-scoped categories with unique `(business, slug)` constraints.
3. **`SocialMediaFolder`** & **`SocialMediaAsset`**: Private tenant-scoped image/video assets with SHA-free UUID storage paths (`content_studio/assets/<business_id>/<uuid><ext>`), MIME/magic-byte verification metadata, and dimensions.
4. **`HashtagCollection`** & **`SocialContentTemplate`**: Reusable content templates and hashtag sets isolated per business.
5. **`SocialPost`**: Master coordinated post tracking `content_version`, `approval_status`, `requires_approval`, `scheduled_at` (UTC), `timezone`, `published_at`, and cancellation metadata.
6. **`SocialPostTarget`**: Per-`ChannelConnection` delivery unit holding customized captions/hashtags/media formats, PostgreSQL lease fields (`locked_at`, `locked_by`, `lease_expires_at`, `processing_token`), `dispatch_outcome`, `idempotency_key`, `provider_container_id`, and `provider_post_id`.
   - Enforces DB unique constraints: `(post, channel_connection)`, non-empty `(business, idempotency_key)`, and non-empty `(business, platform, provider_post_id)`.
7. **`SocialPublishingAttempt`**: Immutable per-attempt dispatch log preserving `attempt_identifier`, `outcome`, `retry_decision`, `provider_container_id`, and `provider_post_id`.
8. **`SocialPostApproval`** & **`SocialPostEvent`**: Immutable approval decision history and full lifecycle/superadmin audit log.
9. **`SocialPostInsight`**: Provider-sourced insight snapshots distinguishing `META_GRAPH_API` vs `UNAVAILABLE` and storing nullable counters (`None` = unavailable, `0` = genuine zero).

## Service Layer (`apps/content_studio/services/`)
- `SocialAccountCapabilityService`: Validates Meta tokens, account types, Page tasks, and publishing scopes.
- `MediaLibraryService`: Validates uploads (extension, MIME, magic bytes, Pillow integrity) and deletion rules.
- `ContentComposerService`: Handles atomic multi-target drafting, platform rule validation, preview payloads, and approval invalidation on edits.
- `ContentApprovalService`: Enforces submission, separation-of-duties approval, change requests, and rejection.
- `FacebookPublishingService` & `InstagramPublishingService`: Official Meta Graph API connectors using `MetaBaseClient`.
- `SocialPublishingService`: Atomic PostgreSQL `FOR UPDATE SKIP LOCKED` target claiming, lease locking, dispatch gating, retry backoff, ambiguous-timeout quarantine (`UNKNOWN`), and recovery.
- `ContentSchedulingService` & `ContentCalendarService`: Timezone normalization, scheduling/rescheduling, cancellation, and Month/Week/Day/List views.
- `AIContentStudioService`: Grounded caption generation, rewriting, hooks/CTAs, and hashtag suggestions logged via `AIUsageLog`.
- `ContentAnalyticsService`: Separates local platform records from Meta Graph API insights.

## Platform Integrations
- **Meta Connections**: Reuses `ChannelConnection` in `apps.integrations`.
- **AI Engine & Knowledge Base**: Uses `AIEngine`, `RAGEngine`, and `ProductService`.
- **Automation Workflows**: `apps/content_studio/signals.py` emits `transaction.on_commit` triggers (`CONTENT_CREATED`, `CONTENT_SUBMITTED`, `CONTENT_APPROVED`, `CONTENT_REJECTED`, `CONTENT_SCHEDULED`, `CONTENT_PUBLISHED`, `CONTENT_FAILED`, `CONTENT_CANCELLED`) consumed by `WorkflowExecutionEngine`.
- **Unified Inbox**: Post detail view links directly to `inbox_list` for handling Page comments and DMs.
