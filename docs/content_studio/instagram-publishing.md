# Instagram Professional Publishing (`InstagramPublishingService`)

## Two-Step Container Flow
Supports both Facebook Login (`graph.facebook.com`) and Instagram Login (`graph.instagram.com`) via `ChannelConnection.api_host`:
1. **Create Media Container (`POST /{ig_id}/media`)**:
   - `IMAGE`: `image_url`, `caption`.
   - `VIDEO` / `REEL`: `media_type="REELS"`, `video_url`, `caption`, `share_to_feed=True`.
   - `CAROUSEL`: Creates 2–10 child containers (`is_carousel_item=True`), polls any video child containers, then creates parent container (`media_type="CAROUSEL"`, `children="id1,id2,..."`).
   - Saves `provider_container_id` immediately on `SocialPostTarget`.
2. **Poll Processing Status (`GET /{container_id}?fields=status_code,status`)**:
   - Waits for `FINISHED`; aborts immediately with `MetaAPIError` on `ERROR` or `EXPIRED`.
3. **Publish Container (`POST /{ig_id}/media_publish`)**:
   - Sends `{"creation_id": container_id}` with **`retry_on_timeout=False`** to prevent duplicate posts.
4. **Permalink & First Comment**:
   - Best-effort `GET /{media_id}?fields=id,permalink` and optional `POST /{media_id}/comments`.

## Public HTTPS Media Requirement
Meta's Instagram Content Publishing API fetches media remotely from `image_url` / `video_url` and cannot accept private `localhost` URLs. Configure an HTTPS `SITE_URL`, `CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL`, or cloud object storage in production.
