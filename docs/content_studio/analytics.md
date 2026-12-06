# Analytics & Meta Provider Insights (`ContentAnalyticsService`)

## Strict Provenance Separation
The Analytics Dashboard (`/business/content-studio/analytics/`) explicitly separates two metric sources:

1. **Local Platform Records (`LOCAL_PLATFORM_RECORDS`)**:
   - Computed directly from PostgreSQL `SocialPost` and `SocialPostTarget` models: total posts, published/scheduled/failed/cancelled counts, platform distribution, format distribution, and daily publishing activity.
2. **Meta Graph API Insights (`META_GRAPH_API` / `UNAVAILABLE`)**:
   - Synced on demand (`Sync Meta Graph Insights` button) or hourly via `sync_content_insights_task`.
   - Stored in `SocialPostInsight` with `retrieved_at` and `metric_definitions`.
   - Nullable integer fields (`reach`, `impressions`, `engagement`, `likes_reactions`, `comments_count`, `shares_count`, `saves_count`, `video_views`) distinguish **unavailable from provider (`None` -> displayed as `Unavailable`)** from genuine **`0`**.
   - Never fabricates or estimates missing Meta insights.
