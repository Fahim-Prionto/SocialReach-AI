# Social Account Connection & Capability Validation

## Reusing Existing `ChannelConnection` Records
Content Studio does not duplicate Meta OAuth models. It connects directly to `apps.integrations.models.ChannelConnection` for `FACEBOOK` and `INSTAGRAM` channels.

## Opt-In Publishing Scopes
Existing messaging-only OAuth defaults remain unchanged so inbox setups are unaffected:
- `FacebookOAuthService.get_authorization_url(..., include_publishing=True)` adds `pages_manage_posts` with `auth_type='rerequest'`.
- `InstagramOAuthService.get_authorization_url(..., include_publishing=True)` adds `instagram_content_publish` and `pages_read_engagement`.
- `InstagramLoginService` already requests `instagram_business_content_publish`.
- Triggered via `/integrations/facebook/connect/?publishing=1` and `/integrations/instagram/connect/?publishing=1`.
- Granted scopes and Page `tasks` are stored inside `ChannelConnection.metadata`.

## Runtime Capability Checks (`SocialAccountCapabilityService`)
Before enabling an account in the Composer, Scheduling, or Worker Dispatch:
1. **Connection Status**: Must be `CONNECTED` with a decryptable `access_token`.
2. **Facebook Page**: Requires `pages_manage_posts` in granted scopes OR `CREATE_CONTENT` / `MANAGE` in Page `tasks`.
3. **Instagram Account**: Must have `account_type` in `{'BUSINESS', 'CREATOR'}` (never `PERSONAL`) and hold `instagram_content_publish` or `instagram_business_content_publish` when scopes are tracked.
4. **Live Refresh**: Business Admins can invoke `POST /business/content-studio/accounts/<conn_pk>/refresh/` to query Graph API metadata/permissions live.
