# Security & Tenant Isolation

## Multi-Tenant Scoping
Every model (`SocialPost`, `SocialPostTarget`, `SocialMediaAsset`, `SocialMediaFolder`, `SocialContentTemplate`, `SocialContentCategory`, `HashtagCollection`, `SocialPostApproval`, `SocialPostEvent`, `SocialPublishingAttempt`, `SocialPostInsight`, `ContentStudioSettings`) carries a foreign key to `businesses.Business`. Every view resolves `business = get_current_business(request)` and scopes queries with `business=business`.

## Role-Based Access Control (`apps/content_studio/permissions.py`)
| Role | View | Create/Upload | Edit | Approve/Reject | Schedule/Publish | Settings/Accounts |
|---|---|---|---|---|---|---|
| `BUSINESS_ADMIN` / `OWNER` | Yes | Yes | Yes | Yes* | Yes | Yes |
| `MANAGER` | Yes | Yes | Yes | Yes* | Yes | Read-only |
| `CONTENT_MANAGER` | Yes | Yes | Yes | Yes* | Yes | Read-only |
| `SALES_AGENT` | Yes | Yes | Yes | No | No | No |
| `CUSTOMER_SUPPORT` | Yes | Yes | No | No | No | No |
| `READ_ONLY` | Yes | No | No | No | No | No |

*Subject to `require_separation_of_duties` blocking self-approval.

## Secret & Upload Protection
- Page/Instagram OAuth tokens remain encrypted inside `ChannelConnection` (`encrypt_credential` / `decrypt_credential`) and are never logged or rendered in templates/responses.
- Media uploads block executables, SVG/HTML/XML scripts, spoofed MIME types, and corrupt payloads, and are served exclusively via authenticated `media_serve_view` with `X-Content-Type-Options: nosniff`.
- Super Admins can immediately halt publishing for any business via `/superadmin/content-studio/`, logged as `SUPERADMIN_SUSPENDED` / `SUPERADMIN_RESTORED`.
