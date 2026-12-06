# Post Composer & Multi-Platform Validation

## Authoring Flow (`ContentComposerService`)
Accessible at `/business/content-studio/composer/` and `/business/content-studio/posts/<id>/edit/`:
- Select one or multiple publish-ready Facebook Pages or Instagram Professional accounts.
- Set shared base copy (`base_caption`, `base_hashtags`, `link_url`, `first_comment`) OR expand per-account overrides (`caption_<conn_id>`, `hashtags_<conn_id>`, `format_<conn_id>`, `first_comment_<conn_id>`).
- Load reusable drafts from `SocialContentTemplate` or insert saved `HashtagCollection` groups.
- Attach validated images/videos from `MediaLibraryService` or upload directly inline via AJAX.
- Inspect live Facebook Page and Instagram Professional card previews as you type.

## Platform Validation Rules
| Rule | Facebook Page | Instagram Professional |
|---|---|---|
| Max Caption Length | 63,206 chars | 2,200 chars |
| Max Hashtags | Uncapped (reasonable) | 30 hashtags |
| Text-Only (`TEXT`) | Allowed (non-empty) | **Rejected** |
| Link Post (`LINK`) | Requires `http(s)://` URL | **Rejected** |
| Image / Carousel | `IMAGE` or 2–10 `CAROUSEL` images | `IMAGE` or 2–10 `CAROUSEL` (image/video) |
| Video / Reel | `VIDEO` | `VIDEO` / `REEL` |

## Versioning & Approval Invalidation
Editing `base_caption`, `base_hashtags`, `link_url`, or targets on an already-`APPROVED` post increments `content_version` and resets `approval_status` to `PENDING` (when approval governance applies), logging `SocialPostApproval.Action.APPROVAL_INVALIDATED` so unreviewed edits cannot go out under stale approval.
