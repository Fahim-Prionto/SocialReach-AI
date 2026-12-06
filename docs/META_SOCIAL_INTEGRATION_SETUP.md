# Meta Social Integrations Setup Guide (Facebook, Messenger & Instagram)

> **SocialReach AI — Step 5 & Step 5.1 Documentation**
> Comprehensive production guide for Meta Graph API v22.0, Facebook Pages, Messenger Platform, and dual-mode Instagram integration (Instagram via Facebook Login and direct Instagram API with Instagram Login).

---

## 1. Overview & Architecture

SocialReach AI integrates with Meta developer platforms using official, hardened APIs:
- **Graph API Version**: Centralized on `v22.0` (configurable via `META_GRAPH_API_VERSION`). Graph API `v20.0` deprecation occurred in September 2026; `v22.0` is active and supported through May 2027.
- **Facebook Pages**: Official Facebook Login for Business (`/dialog/oauth`), Page token retrieval (`/me/accounts`), and Webhook subscriptions (`/{page_id}/subscribed_apps`).
- **Facebook Messenger**: Messenger Platform API (`/me/messages`), Webhook event ingestion (`entry[].messaging[]`), and policy-compliant messaging window checks.
- **Dual Instagram Authorization**:
  - **Method 1: Instagram via Facebook Login**: For businesses managing Instagram Professional accounts linked to Facebook Pages via Meta Business Manager.
  - **Method 2: Instagram API with Instagram Login**: For direct authorization using Instagram account credentials via `api.instagram.com` and `graph.instagram.com`.
- **Durable Webhook Queue & Background Workers**: Supported by Celery workers and Redis broker for asynchronous background processing, rapid acknowledgment (<200ms), exponential backoff retries, and dead-letter handling.
- **Security & Encryption**: All access tokens (Page tokens and Instagram User tokens) are encrypted at rest with Fernet (`FIELD_ENCRYPTION_KEY`) before saving to PostgreSQL. Tokens are never exposed to browsers, logs, or APIs.
- **Signature Validation**: Inbound webhooks are validated using HMAC-SHA256 (`X-Hub-Signature-256`) with constant-time comparison against `META_APP_SECRET`.

---

## 2. Meta for Developers App Setup

### Step 1: Create a Meta App
1. Go to [Meta for Developers](https://developers.facebook.com/) and log in with your Facebook account.
2. Click **My Apps** → **Create App**.
3. Select **Business** as the app type (required for Page, Messenger, and Instagram management).
4. Enter an App Name (e.g., `SocialReach AI Production`).
5. Associate the app with your verified **Meta Business Account** (Business Manager).
6. Click **Create App**.

### Step 2: Add Products to the App
In the App Dashboard, click **Add Product** and add:
- **Facebook Login for Business** (for Facebook Page discovery and authorization)
- **Messenger** (for automated messaging and customer engagement)
- **Instagram** (for Instagram Professional messaging, with both Facebook Login and Instagram Login setups)
- **Webhooks** (for real-time event notifications)

---

## 3. Environment Variables Configuration

Configure these values in your `.env` file (see `.env.example`):

```env
# Meta Developer App Credentials
META_APP_ID=your_meta_app_id_here
META_APP_SECRET=your_meta_app_secret_here
META_GRAPH_API_VERSION=v22.0

# OAuth Redirect URIs (must match Meta App Dashboard exactly)
META_OAUTH_REDIRECT_URI=https://yourdomain.com/business/integrations/facebook/callback/
META_INSTAGRAM_REDIRECT_URI=https://yourdomain.com/business/integrations/instagram/callback/
META_INSTAGRAM_LOGIN_REDIRECT_URI=https://yourdomain.com/business/integrations/instagram/login/callback/

# Webhook Security & Endpoints
META_WEBHOOK_VERIFY_TOKEN=your_random_secret_string_here
META_WEBHOOK_CALLBACK_URL=https://yourdomain.com/webhooks/meta/
META_REQUEST_TIMEOUT=30
WHATSAPP_REQUEST_TIMEOUT=30

# Messaging Window Compliance
MESSENGER_AD_REFERRAL_WINDOW_HOURS=168

# Credential Encryption (AES-128 Fernet)
# Generate via: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
FIELD_ENCRYPTION_KEY=your_generated_fernet_key_here

# Celery & Redis Production Configuration
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
WEBHOOK_QUEUE_BACKEND=celery
```

---

## 4. Configuring Facebook Login for Business

1. In the Meta App Dashboard, navigate to **Facebook Login for Business** → **Settings**.
2. Under **Valid OAuth Redirect URIs**, add:
   ```
   https://yourdomain.com/business/integrations/facebook/callback/
   ```
3. Enable **Client OAuth Login** and **Web OAuth Login**.
4. Set **Enforce HTTPS** to `Yes`.

### Required Scopes Requested by SocialReach AI:
- `pages_show_list`: Allows retrieving Pages the user manages.
- `pages_read_engagement`: Allows reading Page metadata and profile pictures.
- `pages_manage_metadata`: Allows subscribing Pages to webhook applications.
- `pages_messaging`: Allows sending and receiving Facebook Messenger messages on behalf of the Page.

---

## 5. Dual Instagram Authorization Methods

SocialReach AI supports two distinct authorization pathways for Instagram Professional accounts:

### Method A: Instagram via Facebook Login (Recommended for Page-linked accounts)
- **Start Route**: `/business/integrations/instagram/connect/`
- **Callback Route**: `/business/integrations/instagram/callback/`
- **Host**: `https://graph.facebook.com/v22.0`
- **Scopes**: `pages_show_list,pages_read_engagement,instagram_basic,instagram_manage_messages`
- **Token Type**: Page Access Token with linked Instagram Business Account privileges.

### Method B: Instagram API with Instagram Login (Direct Instagram Credentials)
- **Start Route**: `/business/integrations/instagram/login/connect/`
- **Callback Route**: `/business/integrations/instagram/login/callback/`
- **Authorization Endpoint**: `https://api.instagram.com/oauth/authorize`
- **Token Exchange**: `POST https://api.instagram.com/oauth/access_token`
- **Long-Lived Upgrade**: `GET https://graph.instagram.com/access_token?grant_type=ig_exchange_token...`
- **API Host**: `https://graph.instagram.com/v22.0`
- **Scopes**:
  - `instagram_business_basic`
  - `instagram_business_manage_messages`
  - `instagram_business_manage_comments`
  - `instagram_business_content_publish`
- **Token Type**: Encrypted Instagram User Access Token (~60 days validity).
- **Configuration in Meta Dashboard**: Under **Instagram** → **API Setup with Instagram Login**, add `https://yourdomain.com/business/integrations/instagram/login/callback/` to OAuth Redirect URIs.

---

## 6. Messaging Window Compliance (Meta Policies)

SocialReach AI strictly enforces Meta's messaging policies across all outbound communication:

### 1. Standard 24-Hour Customer Service Window
- Applies to all organic customer interactions (direct page messages, story replies, organic user outreach).
- Outbound responses are permitted within 24 hours of the customer's last inbound message.
- If more than 24 hours have elapsed without a customer message, outbound free-form sending is automatically rejected with an explanatory message.

### 2. Documented Exception: Click-to-Messenger & Click-to-Direct Ad Referrals
- When a customer initiates a conversation via an eligible **Click-to-Messenger** or **Click-to-Direct** ad, Meta grants an extended messaging window (up to 7 days / 168 hours).
- Inbound webhooks automatically detect and extract ad referral metadata (`referral.source == 'ADS'`, `referral.ad_id`, `ad_title`).
- The system permits promotional and conversational replies throughout the active 7-day ad referral window.

### 3. Policy on Human Agent & Message Tags
- Human Agent tags and Message Tags (`POST_PURCHASE_UPDATE`, `CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE`) are strictly limited by Meta to qualified transactional events.
- They are **not** general-purpose bypasses for marketing or unrestricted customer outreach. SocialReach AI complies with this policy by rejecting arbitrary bypass attempts.

---

## 7. Webhook Configuration

### Unified Webhook Endpoint (`/webhooks/meta/`)
1. Go to **Webhooks** in the Meta Developer sidebar.
2. Select **Page** from the dropdown and click **Subscribe to this object**:
   - **Callback URL**: `https://yourdomain.com/webhooks/meta/`
   - **Verify Token**: Exact string from `META_WEBHOOK_VERIFY_TOKEN`.
   - Fields: `messages`, `messaging_postbacks`, `message_reads`, `message_deliveries`.
3. Select **Instagram** from the dropdown:
   - **Callback URL**: `https://yourdomain.com/webhooks/meta/`
   - **Verify Token**: Exact string from `META_WEBHOOK_VERIFY_TOKEN`.
   - Fields: `messages`.

---

## 8. Celery & Redis Production Deployment

SocialReach AI processes all webhooks asynchronously in production to guarantee immediate HTTP 200 acknowledgments to Meta (< 200ms).

### Starting the Celery Worker
Run the Celery worker process alongside the Django application:
```bash
# Production worker (Linux / Container)
celery -A config worker --loglevel=info --concurrency=4

# Windows local development (solo pool)
celery -A config worker --loglevel=info -P solo
```

### Starting the Celery Beat Scheduler (Optional)
```bash
celery -A config beat --loglevel=info
```

### Queue Monitoring & Recovery Management Command
For maintenance, worker recovery after restarts, or cron-based fallback:
```bash
# Process pending events and recover stalled workers
python manage.py process_meta_webhook_queue --limit 50 --retry-stalled --retry-failed
```

Recommended crontab entry (backup safety net):
```cron
*/5 * * * * /path/to/.venv/bin/python /path/to/manage.py process_meta_webhook_queue --retry-stalled >> /var/log/socialreach_webhooks.log 2>&1
```

---

## 9. Meta App Review & Production Permissions

Before opening the platform to non-developer users, submit your Meta App for Review with these permissions:
1. `pages_show_list`
2. `pages_read_engagement`
3. `pages_manage_metadata`
4. `pages_messaging`
5. `instagram_business_basic`
6. `instagram_business_manage_messages`
