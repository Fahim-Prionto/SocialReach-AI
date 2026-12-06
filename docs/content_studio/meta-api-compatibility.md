# Meta Graph API Compatibility Matrix (`META_GRAPH_API_VERSION = v22.0`)

Verified against official Meta for Developers documentation for Facebook Pages API and Instagram Platform Content Publishing & Insights APIs as of Graph API **v22.0** (current).

> **Note:** Existing WhatsApp Cloud API, Facebook Messenger, and Instagram DM integrations are preserved without modifying their default messaging OAuth scopes (`FACEBOOK_REQUIRED_PERMISSIONS`, `INSTAGRAM_REQUIRED_PERMISSIONS`).

---

## 1. Publishing Compatibility Matrix

| Platform | Publishing Format | Required Account Type | Required Permissions / Scopes | Official API Endpoint | API Version / Host | Implementation Status | Verification Result |
|---|---|---|---|---|---|---|---|
| **Facebook Page** | `TEXT` (status update) | Published Facebook Page with Page Access Token & user Page task (`CREATE_CONTENT` or `MANAGE`) | `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` | `POST /{page_id}/feed` (`message`) | `v22.0` (`graph.facebook.com`) | Implemented in `FacebookPublishingService` | Verified endpoint, Page ID, & `retry_on_timeout=False` (mocked tests) |
| **Facebook Page** | `LINK` (status + URL) | Same as above | Same as above | `POST /{page_id}/feed` (`message`, `link`) | `v22.0` (`graph.facebook.com`) | Implemented in `FacebookPublishingService` | Verified HTTP(S) validation & payload (mocked tests) |
| **Facebook Page** | `IMAGE` (single photo) | Same as above | Same as above | `POST /{page_id}/photos` (`url` via signed endpoint or multipart `source`, `published=true`) | `v22.0` (`graph.facebook.com`) | Hardened to prefer short-lived signed HTTPS delivery URL when public origin exists | Verified `post_id` / `id` extraction (mocked tests) |
| **Facebook Page** | `CAROUSEL` (2–10 photos) | Same as above | Same as above | Stage each: `POST /{page_id}/photos` (`published=false`), then `POST /{page_id}/feed` (`attached_media`) | `v22.0` (`graph.facebook.com`) | Hardened all staging & feed POSTs to `retry_on_timeout=False` | Verified `attached_media` payload (mocked tests) |
| **Facebook Page** | `VIDEO` | Same as above | Same as above | `POST /{page_id}/videos` (`file_url` or multipart `source`) | `v22.0` (`graph.facebook.com`) | Implemented in `FacebookPublishingService` | Verified endpoint & size limits (mocked tests) |
| **Instagram (via Facebook Login)** | `IMAGE` (JPEG/PNG) | Instagram Professional (`BUSINESS` or `CREATOR`) linked to a Facebook Page (`CREATE_CONTENT`/`MANAGE` task) | `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`, `pages_show_list` | 1. `POST /{ig_user_id}/media` (`image_url`, `caption`)<br>2. `GET /{container_id}?fields=status_code,status`<br>3. `POST /{ig_user_id}/media_publish` (`creation_id`) | `v22.0` (`graph.facebook.com`) | Implemented + short-lived signed HTTPS media delivery | Verified container lifecycle & `retry_on_timeout=False` (mocked tests) |
| **Instagram (via Instagram Login)** | `IMAGE` (JPEG/PNG) | Instagram Professional (`BUSINESS` or `CREATOR`) authorized via Business Login for Instagram | `instagram_business_basic`, `instagram_business_content_publish` | Same 2-step container flow on `graph.instagram.com` | `v22.0` (`graph.instagram.com`) | Fixed `InstagramOAuthService` & `InstagramLoginService` scope persistence | Verified scopes & host selection |
| **Instagram (Both Paths)** | `CAROUSEL` (2–10 images/videos) | Instagram Professional (`BUSINESS` / `CREATOR`) | Path-specific (`instagram_content_publish` or `instagram_business_content_publish`) | Child containers (`is_carousel_item=true`) -> Parent (`media_type=CAROUSEL`, `children`) -> poll -> `media_publish` | `v22.0` | Implemented in `InstagramPublishingService` | Verified mixed carousel & status polling (mocked tests) |
| **Instagram (Both Paths)** | `VIDEO` / `REEL` | Instagram Professional (`BUSINESS` / `CREATOR`) | Path-specific (`instagram_content_publish` or `instagram_business_content_publish`) | `POST /{ig_user_id}/media` (`media_type=REELS`, `video_url`, `share_to_feed=true`) -> poll -> `media_publish` | `v22.0` | Implemented in `InstagramPublishingService` | Verified Reels flow (`VIDEO` mapped to `REELS` per Meta deprecation) |
| **Instagram** | `TEXT` / `LINK` | Not Supported | N/A | N/A | N/A | Rejected at Capability, Composer & Dispatch gates | Verified blocked |
| **Instagram** | Personal Account | `PERSONAL` (Not Supported) | N/A | N/A | N/A | Rejected by `SocialAccountCapabilityService` | Verified blocked (`ACCOUNT_UNSUPPORTED`) |

---

## 2. Insights & Quota Compatibility Notes (`v22.0`)

### Facebook Page Post Insights (`GET /{post_id}/insights`)
- **Deprecated in v22.0+**: Legacy `post_impressions`, `post_impressions_organic`, `post_impressions_paid`, `post_impressions_fan`, `post_impressions_unique` return `(#100) The value must be a valid insights metric`.
- **Current Replacement**: Query `post_media_view` safely (and summary fields `reactions.summary(true).limit(0),comments.summary(true).limit(0),shares,permalink_url`), falling back gracefully without overwriting valid stored snapshots when insights permissions (`pages_read_engagement`) or metrics are unavailable.

### Instagram Media Insights (`GET /{ig_media_id}/insights`)
- **Deprecated in v22.0+ / April 2025**: Legacy `impressions`, `plays`, `clips_replays_count`, `video_views`, `ig_reels_aggregated_all_plays_count` are deprecated and replaced by the unified **`views`** metric.
- **Current Supported Metrics**: `views`, `reach`, `saved`, `shares`, `total_interactions` (plus `like_count`, `comments_count` on `GET /{ig_media_id}`), queried safely with per-metric resilience because some metrics vary across media types (`IMAGE` vs `CAROUSEL` vs `REELS`).

### Instagram Publishing Quota & Error Codes
- **`GET /{ig_user_id}/content_publishing_limit?fields=quota_usage,config`**: Rolling 24-hour API publishing quota (up to 100 posts/24h depending on account tier; legacy limit 50).
- **HTTP 400 Error `9` / Subcode `2207042`**: 24-hour Content Publishing limit reached -> handled as retryable/quota backoff without blind hammering.
- **HTTP 400 Error `4` / Subcode `2207051`**: Action blocked / spam protection checkpoint -> non-retryable failure requiring user action in IG app.
- **HTTP 400 Error `25` / Subcode `2207050`**: Instagram Professional account restricted -> marks account health `ACCOUNT_UNAVAILABLE`.
- **HTTP 400 Error `24` / Subcode `2207006` or `2207008`**: Container missing/expired -> surface clearly without leaking stale state.

---

## 3. Meta App Review & Production Prerequisites
1. **Facebook Pages Publishing**: Requires App Review approval for `pages_manage_posts`, `pages_read_engagement`, and `pages_show_list` (plus `pages_messaging` if also using Unified Inbox). Business Verification is required for Advanced Access.
2. **Instagram Content Publishing**:
   - Facebook Login path: App Review for `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`, `pages_show_list`, plus Business Verification and Page Publishing Authorization (PPA) where applicable.
   - Instagram Login path: App Review for `instagram_business_basic`, `instagram_business_content_publish`.
3. **Media Reachability**: Instagram Content Publishing API requires Meta's crawler servers to download media via a publicly reachable **HTTPS** endpoint (`media_public_delivery_view` signed token URL in Content Studio, backed by HTTPS `SITE_URL` / CDN).
4. **Live Testing Limitation**: Live App Review / production Meta Page & Instagram endpoints were **not** exercised in this local environment; API compatibility was verified against official Meta Graph v22.0 specifications and automated mocked tests.
