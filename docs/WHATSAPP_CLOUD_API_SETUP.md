# WhatsApp Business Cloud API Setup Guide

> **SocialReach AI — Step 4 Documentation**
> This guide explains how to configure the WhatsApp Business Cloud API integration.

---

## Prerequisites

- A **Meta for Developers** account: https://developers.facebook.com
- A **Meta Business Account** (Business Suite)
- A **WhatsApp Business Account (WABA)**
- A verified business phone number
- Python `cryptography` and `requests` packages installed (included in Step 4)

---

## 1. Create a Meta App

1. Go to https://developers.facebook.com/apps/
2. Click **Create App**
3. Select **Business** as the app type
4. Fill in the app name (e.g., "SocialReach AI")
5. Associate it with your **Meta Business Account**
6. After creation, click **Add Product** → select **WhatsApp**

---

## 2. Get WhatsApp Credentials

### From the App Dashboard → WhatsApp → API Setup:

| Credential | Where to find it |
|---|---|
| **Phone Number ID** | Listed under "From" phone number |
| **WhatsApp Business Account ID (WABA ID)** | Shown on the same page |
| **Temporary Access Token** | Generated on the API Setup page (expires in 24h) |

> **Important:** For production, create a **System User** in Meta Business Suite and generate a **permanent access token**.

### Generating a Permanent Access Token:

1. Go to **Meta Business Suite** → **Settings** → **System Users**
2. Create a new System User with **Employee** role
3. Add assets: assign the WhatsApp app and Business Account
4. Click **Generate Token**
5. Select your app and check these permissions:
   - `whatsapp_business_messaging`
   - `whatsapp_business_management`
6. Copy the generated token — **store it immediately** (it won't be shown again)

---

## 3. Configure SocialReach AI

### A. Generate a Fernet encryption key

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy the output and add it to `.env`:

```
FIELD_ENCRYPTION_KEY=<paste-the-generated-key-here>
```

### B. Set Meta credentials in `.env`

```env
META_APP_ID=<your-app-id>
META_APP_SECRET=<your-app-secret>
META_WEBHOOK_VERIFY_TOKEN=<a-random-secret-string-you-choose>
META_GRAPH_API_VERSION=v22.0
```

> `META_WEBHOOK_VERIFY_TOKEN` is a string **you choose** — it must match what you enter in the Meta webhook configuration panel.

### C. Connect a number via the UI

1. Log in as a Business Admin
2. Navigate to **Integrations → WhatsApp**  
   URL: `http://localhost:8000/business/integrations/whatsapp/`
3. Click **Add Number**
4. Fill in the form:
   - **Connection Name**: friendly label
   - **WABA ID**: from Meta dashboard
   - **Phone Number ID**: from Meta dashboard
   - **Display Phone Number**: e.g. +1 555 123 4567
   - **Access Token**: your permanent system user token
   - **App Secret** (optional): from Meta App → Settings → Basic
5. Click **Connect & Verify** — the system calls the Meta API to confirm the token is valid

---

## 4. Configure the Webhook

### A. Set the webhook URL

In the Meta Developer dashboard → **WhatsApp → Configuration**:

```
Webhook URL: https://yourdomain.com/webhooks/whatsapp/
Verify Token: <same value as META_WEBHOOK_VERIFY_TOKEN in your .env>
```

### B. Subscribe to webhook fields

Under **Webhook Fields**, enable:
- ✅ `messages`

### C. Local development with ngrok

Since Meta cannot reach `localhost`, use ngrok to expose your local server:

```bash
# Install ngrok: https://ngrok.com/download
ngrok http 8000
```

Copy the HTTPS URL (e.g. `https://abc123.ngrok.io`) and set:

```
Webhook URL: https://abc123.ngrok.io/webhooks/whatsapp/
```

> **Note:** ngrok URLs change on each restart. Use a paid plan or ngrok config for a stable tunnel.

---

## 5. Test the Integration

### Send a test message (Meta Test Environment)

1. In Meta Developer dashboard → WhatsApp → API Setup
2. Add a test phone number to the **To** field (must be in your test contacts)
3. Click **Send Message** → verify it reaches your phone

### Trigger an inbound webhook

Send a WhatsApp message FROM your test phone TO the business number. The webhook will fire and you should see:
- A new **Contact** created (or matched)
- A new **Conversation** in the Unified Inbox
- The message text visible in the message thread

### Check webhook events in Admin

Go to `http://localhost:8000/admin/unified_inbox/webhookevent/` to inspect received events and their processing status.

---

## 6. Celery Background Queue & Retry Processing

WhatsApp webhooks are acknowledged immediately (<200ms) with HTTP 200 and dispatched for background processing via Celery workers and Redis.

### Running Celery Worker in Production
```bash
# Production worker
celery -A config worker --loglevel=info --concurrency=4

# Windows local dev (solo pool)
celery -A config worker --loglevel=info -P solo
```

### Manual Queue Processing & Failed Webhook Retries
If a webhook fails to process (transient network error or Meta API outage), the task automatically retries with exponential backoff up to 5 times. If retries are exhausted, the event enters the dead-letter state (`FAILED`). You can re-run queue processing manually:

```bash
python manage.py process_meta_webhook_queue --limit 100 --retry-failed --retry-stalled
```

Schedule this as a backup cron job in production:

```cron
*/5 * * * * /path/to/.venv/bin/python /path/to/manage.py process_meta_webhook_queue --limit 100 --retry-stalled >> /var/log/socialreach_webhooks.log 2>&1
```

---

## 7. Production Checklist

- [ ] Business Verification complete in Meta Business Suite
- [ ] App Review submitted for `whatsapp_business_messaging`
- [ ] `DEBUG=False` in production
- [ ] `SECRET_KEY` is a long random string
- [ ] `FIELD_ENCRYPTION_KEY` stored securely (not in code)
- [ ] HTTPS enforced (WhatsApp requires TLS on webhook URL)
- [ ] Webhook URL reachable from Meta servers
- [ ] `META_APP_SECRET` set for HMAC validation
- [ ] Permanent System User token (not temporary 24h token)
- [ ] DB backups configured
- [ ] Log monitoring set up (never log tokens or secrets)

---

## 8. Security Notes

- Access tokens are encrypted with **Fernet (AES-128)** before being written to PostgreSQL
- The raw token is **never logged**, even on errors
- The Django Admin excludes `access_token_encrypted` from all display fields
- Webhook signatures (HMAC-SHA256) are validated before any payload is processed
- Duplicate webhooks are detected via SHA-256 of the raw body (`dedup_key`)
- Tenant isolation is enforced at the ORM queryset level in every API view

---

## 9. Troubleshooting

| Issue | Solution |
|---|---|
| "ImproperlyConfigured: FIELD_ENCRYPTION_KEY is not set" | Generate a key and add it to `.env` |
| Webhook verification returns 403 | Check `META_WEBHOOK_VERIFY_TOKEN` matches exactly |
| "Connection verified failed" | Check Phone Number ID and access token; ensure token has `whatsapp_business_messaging` |
| Messages not appearing in inbox | Check `WebhookEvent` status in Admin; run `process_webhook_queue --retry-failed` |
| "No inbound message within 24 hours" | The 24-hour session window is closed; use a template message via the Meta API |

---

## 10. Architecture Overview

```
Meta Cloud API
    │
    ├─ Webhook POST → /webhooks/whatsapp/
    │       ├─ HMAC-SHA256 validation
    │       ├─ SHA-256 dedup_key → WebhookEvent stored
    │       └─ WhatsAppWebhookService.process_webhook_event()
    │               ├─ WhatsAppMessageService (inbound messages)
    │               │       ├─ Normalize phone (+prefix)
    │               │       ├─ get_or_create Contact
    │               │       ├─ get_or_create Conversation
    │               │       └─ create Message
    │               └─ WhatsAppStatusService (delivery statuses)
    │                       ├─ Find Message by external_message_id
    │                       ├─ Update delivery_status
    │                       └─ Create MessageStatusEvent
    │
    └─ Outbound: Business Admin → Unified Inbox UI
            └─ POST /business/inbox/api/conversations/<id>/send/
                    └─ WhatsAppMessageService.send_text_message()
                            ├─ Check 24h session window
                            ├─ Create Message (QUEUED)
                            ├─ WhatsAppClient.send_text_message()
                            └─ Update Message (SENT / FAILED)
```

---

*Generated by SocialReach AI — Step 4 implementation.*
