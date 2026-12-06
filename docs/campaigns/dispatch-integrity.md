# Campaign Dispatch Integrity & Provider Outcome Architecture

## 1. End-to-End Dispatch Lifecycle

Every campaign recipient moves through a strictly enforced state machine (`CampaignRecipientStateMachine`):

```
PENDING ──► PROCESSING ──► SENT ──► DELIVERED ──► READ
   │            │           │
   │            ├──► FAILED (Rejected / Retries Exhausted)
   │            ├──► SKIPPED (Policy Blocked / Opted Out / Suppressed)
   │            └──► PENDING (Retryable Failure w/ Exponential Backoff)
   │
   ├──► SKIPPED (Opted Out / Invalid Destination)
   └──► CANCELLED (Campaign Cancelled Before Dispatch)
```

Backwards transitions (e.g., `READ -> DELIVERED`, `SENT -> PENDING`, `CANCELLED -> PENDING`) and overwriting terminal states (`READ`, `FAILED`, `SKIPPED`, `CANCELLED`) raise `InvalidRecipientTransitionError`.

---

## 2. Ambiguous Timeout & Unknown Outcome Handling

When calling external Meta Graph APIs (`POST /{id}/messages`), an HTTP `ReadTimeout` or post-connect network interruption does **not** prove the message was rejected — Meta may have already accepted and delivered the message.

### Prevention Controls
1. **No Transport Retries on Non-Idempotent POSTs**:
   - `WhatsAppClient._request(..., retry_on_timeout=False)` and `MetaBaseClient.request(..., retry_on_timeout=False)` immediately raise `WhatsAppAmbiguousTimeoutError` / `MetaAmbiguousTimeoutError` on `ReadTimeout` or ambiguous `RequestException` during `POST` calls instead of re-sending up to 3 times.
2. **Explicit `DispatchOutcome` Classification**:
   - `ACCEPTED` -> Transition to `SENT`, record `provider_message_id`, increment `sent_count` & monthly quota.
   - `UNKNOWN` -> Record `CampaignDispatchAttempt(outcome=UNKNOWN, retry_decision=RECONCILE_REQUIRED)` and leave recipient in `PROCESSING` (`lease_expires_at=None`, `next_retry_at=None`). **Auto-retry is strictly suppressed.**
   - `RETRYABLE_FAILURE` (HTTP `429`, `500`, `502`, `503`, `504`, `ConnectTimeout`) -> Transition `PROCESSING -> PENDING` with exponential backoff (`5m`, `10m`, `20m`).
   - `REJECTED` / `TERMINAL_FAILURE` (HTTP `4xx` except `429`, policy violations, `ValueError`) -> Transition `PROCESSING -> FAILED`, `DO_NOT_RETRY`.

---

## 3. Channel Policy Enforcement (`ChannelPolicyService`)

Evaluated during scheduling AND immediately before every individual recipient dispatch:

- **WhatsApp Business Cloud API**:
  - Outside the 24-hour customer care window, campaigns **must** use an approved Meta WhatsApp template (`whatsapp_template_name` / `is_whatsapp_official=True`) via `WhatsAppMessageService.send_template_message()`.
  - Free-form text (`send_text_message`) is permitted only when an active inbound message exists within the last 24 hours.
- **Facebook Messenger**:
  - Enforces active standard 24h customer care window or verified Click-to-Messenger Ad Referral window via `MessengerService.check_messaging_eligibility()`.
- **Instagram Direct Messaging**:
  - Requires a connected Professional (`BUSINESS` / `CREATOR`) account (`PERSONAL` accounts are rejected) and an active messaging window via `InstagramService.check_messaging_eligibility()`.
