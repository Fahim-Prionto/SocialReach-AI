# Facebook Page Publishing (`FacebookPublishingService`)

## Official Graph API Endpoints
Uses `MetaBaseClient` (`META_GRAPH_API_VERSION = v22.0`) authenticated with the connected Page's decrypted access token:
- **`TEXT`**: `POST /{page_id}/feed` with `{"message": text}` (`retry_on_timeout=False`).
- **`LINK`**: `POST /{page_id}/feed` with `{"message": text, "link": link_url}` (`retry_on_timeout=False`).
- **`IMAGE`**: `POST /{page_id}/photos` using HTTPS `url` when public `SITE_URL` / `CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL` is configured, or multipart `source` upload from local `MEDIA_ROOT` storage. Prefers returned `post_id` over `id`.
- **`CAROUSEL` (Multi-Image)**: Stages 2–10 images via `POST /{page_id}/photos` with `published=False`, then publishes `POST /{page_id}/feed` with `attached_media=[{"media_fbid": ...}]` (`retry_on_timeout=False`).
- **`VIDEO`**: `POST /{page_id}/videos` via HTTPS `file_url` or multipart binary upload (`source`).
- **First Comment**: Best-effort `POST /{provider_post_id}/comments` when `first_comment` is provided; failures record a warning without failing the published post.

## Duplicate Prevention
Terminal publishing POST calls set `retry_on_timeout=False`. Network/read timeouts raise `MetaAmbiguousTimeoutError` immediately rather than silently retrying inside HTTP transport.
