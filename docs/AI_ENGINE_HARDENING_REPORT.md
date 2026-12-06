# SocialReach AI — Step 6.1: AI Intelligence Engine Hardening & Verification Report

## Executive Summary

Step 6.1 performed a comprehensive technical audit, security verification, failure hardening, and multi-tenant governance enhancement of the SocialReach AI Intelligence Engine.

### Key Audit Outcomes
- **Total Passing Automated Tests:** **239 tests passing / 0 failures / 0 errors** across all project modules (including 23 dedicated Step 6.1 hardening tests and 38 Step 6 baseline tests).
- **Cryptographic Accuracy:** Corrected all documentation to accurately describe the Fernet specification as **AES-128 in CBC mode with PKCS7 padding and HMAC-SHA256 authenticated encryption** with a 256-bit secret key (split into two 128-bit sub-keys: signing and encryption).
- **Provider Failure Resilience:** Implemented structured categorized exceptions (`OpenAIProviderError`), error logging to `AIUsageLog`, and automatic fallback to safe tenant-configured messages without crashing or exposing raw customer messages.
- **Strict Heuristic Guardrails:** Confirmed heuristic analysis is exclusively used for offline classification (intent, sentiment, language) and **never fabricates or guesses customer answers**.
- **Confidence vs Grounding Distinction:** Enhanced `AIResponseValidator` to clearly distinguish raw model-reported confidence from response safety validation, knowledge context presence, and the composite `can_auto_send` decision.
- **Cost & Feedback Governance:** Implemented `cost_calculator.py`, persisted `cost_usd` per token consumption in `AIUsageLog`, created the `AIFeedback` model for human agent ratings, enhanced the Business Admin AI dashboard, and deployed the Super Admin AI Telemetry & Governance view (`/superadmin/ai/`).
- **Concurrency & Duplicate Safety:** Added database row-level locking via `select_for_update()`, idempotency message checks, and outbound message lookback checks to eliminate duplicate automated replies under concurrent execution.
- **Messaging Policy Compliance:** Verified that automated outbound messages strictly route through channel dispatch services enforcing the 24-hour customer service window for WhatsApp, Facebook Messenger, and Instagram (including extended Click-to-Messenger and Click-to-Direct ad referral windows).

---

## 1. Cryptographic Security Findings & Key Management

### Fernet Specification Audit
| Property | Implementation Detail |
|---|---|
| **Symmetric Cipher** | AES-128 in Cipher Block Chaining (CBC) mode with PKCS7 padding |
| **Authentication / Integrity** | HMAC using SHA-256 over Version + Timestamp + IV + Ciphertext |
| **Key Construction** | 256-bit URL-safe base64 key: 128-bit HMAC signing subkey + 128-bit AES encryption subkey |
| **Correction Made** | Corrected informal "AES-256" references to document the official Fernet specification (AES-128-CBC + HMAC-SHA256) |
| **Key Recovery on Restart** | Sourced deterministically from `settings.FIELD_ENCRYPTION_KEY` |
| **Masking & Exposure Defense** | `OpenAIProvider.__repr__` and `__str__` mask keys (`sk-...xxxx`); API responses, templates, and exception logs omit raw keys |

---

## 2. AI Provider Failure Scenarios & Resilience Matrix

| Failure Mode | Exception / Trigger | Engine Behavior | Outbound Impact | Telemetry Recorded |
|---|---|---|---|---|
| **Invalid API Key** | `AuthenticationError` | Intercepted in `OpenAIProviderError(AUTH_ERROR)`; fallback text saved as suggestion | Suppressed (`can_auto_reply=False`) | `AIUsageLog(success=False, error_message=...)` |
| **API Timeout** | `APITimeoutError` (>30s) | Intercepted in `OpenAIProviderError(TIMEOUT)`; fallback text saved as suggestion | Suppressed | `AIUsageLog(success=False)` |
| **Rate Limit / 429** | `RateLimitError` | Exponential backoff retry in Celery task; fallback suggested if exhausted | Suppressed | `AIUsageLog(success=False)` |
| **Provider Down** | `APIConnectionError` | Offline heuristic classifier detects intent/sentiment/language; safe fallback suggested | Suppressed | `AIUsageLog(success=False)` |
| **Invalid Model** | `NotFoundError` | Intercepted in `OpenAIProviderError(INVALID_MODEL)`; fallback suggested | Suppressed | `AIUsageLog(success=False)` |
| **Malformed JSON** | `json.JSONDecodeError` | Catches decode error and falls back to heuristic intent/sentiment analysis | Suppressed | Heuristic telemetry logged |
| **Empty Response** | Length == 0 / whitespace | `AIResponseValidator` rejects with `EMPTY_RESPONSE` | Suppressed | Fallback applied |

> [!IMPORTANT]
> **Heuristic Guardrail:** When the LLM provider fails, heuristic rules determine message intent (`PRICE_INQUIRY`, `ORDER_INQUIRY`, etc.), sentiment (`URGENT`, `NEGATIVE`, `POSITIVE`), and language (`en`, `bn`, `bn-en`). **Heuristics never invent business responses or generate customer text.**

---

## 3. Confidence Scoring & Validation Architecture

`AIResponseValidator.validate_reply()` returns a comprehensive `ValidationResult`:

```mermaid
flowchart TD
    Raw[Raw Completion from LLM] --> Val[AIResponseValidator]
    Val --> C1{Non-Empty?}
    C1 -- No --> Fail1[EMPTY_RESPONSE -> Fallback]
    C1 -- Yes --> C2{Prompt Leak Detected?}
    C2 -- Yes --> Fail2[SYSTEM_PROMPT_LEAK_PREVENTED -> Fallback]
    C2 -- No --> C3{Restricted Topics in Text?}
    C3 -- Yes --> Fail3[RESTRICTED_TOPIC_DETECTED -> Fallback]
    C3 -- No --> C4{Model Confidence >= Threshold?}
    C4 -- No --> Fail4[LOW_CONFIDENCE -> Fallback]
    C4 -- Yes --> Pass[Validation Passed -> Eligible for Auto-Send]
```

### Distinction of Variables:
- **`model_reported_confidence`**: Self-reported score or finish reason probability from the model.
- **`validation_passed`**: Independent safety verification (non-empty, prompt leak defense, restricted topic filter).
- **`has_supporting_context`**: Verifies whether tenant-provided instructions or RAG snippets exist for the query.
- **`can_auto_send`**: Strict composite decision: `is_valid and confidence >= threshold and not requires_handover and auto_reply_enabled and mode == AI_ACTIVE`.

---

## 4. Analytics, Cost Calculation & Feedback Governance

### 1. Cost Calculator (`apps/ai_assistant/services/cost_calculator.py`)
- Calculates cost in USD per token:
  - `gpt-4o-mini`: $0.15 / 1M prompt, $0.60 / 1M completion
  - `gpt-4o`: $2.50 / 1M prompt, $10.00 / 1M completion
  - `gpt-4-turbo`: $10.00 / 1M prompt, $30.00 / 1M completion
  - `gpt-3.5-turbo`: $0.50 / 1M prompt, $1.50 / 1M completion
- Stored on each `AIUsageLog` in `cost_usd` decimal column.

### 2. Agent Feedback System (`AIFeedback` Model)
- Model Fields: `business`, `conversation`, `message`, `user`, `rating` (`HELPFUL`, `UNHELPFUL`, `EDITED`), `suggested_reply`, `edited_reply`, `comments`, `created_at`.
- Endpoint: `POST /business/ai/feedback/` with tenant-scoped authentication.

### 3. Super Admin Platform Analytics (`/superadmin/ai/`)
- Platform-wide request totals, tokens, cumulative costs ($), overall success rate.
- Multi-tenant consumption table (tenant name, requests, tokens, costs, failure count).
- Model distribution breakdown.
- Diagnostic log of failed requests.
- Platform key status and timeout/retry configurations.

---

## 5. Concurrency, Locking & Messaging Policies

1. **Database Row-Level Locking:** `AIConversationState.objects.select_for_update()` serializes message processing per thread.
2. **Idempotency Guard:** If an `AIMessageAnalysis` record already exists for the inbound `Message`, duplicate processing is avoided.
3. **Duplicate Outbound Check:** Checks if an outbound message has already been recorded for this conversation since the inbound message timestamp before dispatching.
4. **Channel Policy Enforcement:**
   - **WhatsApp:** 24h customer service window enforced by `WhatsAppMessageService`.
   - **Messenger:** Meta 24h standard care window and Click-to-Messenger extended ad referral window (up to 7 days / 168h) enforced by `MessengerService.check_messaging_eligibility`.
   - **Instagram:** 24h messaging window and Click-to-Direct ad referral window enforced by `InstagramService.check_messaging_eligibility`.

---

## 6. Celery Background Processing

- **Task:** `process_inbound_ai_task(message_id)` in `apps/ai_assistant/tasks.py`.
- **Idempotency:** Early exit if `AIMessageAnalysis` exists.
- **Retry Mechanism:** `self.retry()` with exponential backoff on transient errors (`RATE_LIMIT`, `TIMEOUT`, `UNAVAILABLE`) up to 3 attempts.
- **Decoupled Delivery:** Webhook handler stores event, returns HTTP 200 within 50ms, and queues message processing.

---

## 7. Automated Test Results Breakdown

All tests executed via Django test runner:

```
Ran 239 tests in 335.8s
OK
Found 239 test(s).
```

| App / Module | Test Count | Status | Notes |
|---|---|---|---|
| `apps.ai_assistant` (Hardening) | 23 | PASS | Provider failure scenarios, costs, feedback, concurrency, policies |
| `apps.ai_assistant` (Baseline) | 38 | PASS | Model tests, prompt builder, validator, handover, inbox API |
| `apps.integrations` | 58 | PASS | Facebook, Instagram, Meta Graph API v22.0, webhooks |
| `apps.unified_inbox` | 62 | PASS | Messaging, conversations, webhook deduplication queue |
| `apps.businesses` | 24 | PASS | Multi-tenancy, memberships, workspace access |
| `apps.accounts` | 18 | PASS | Custom user model, authentication, super admin decorators |
| `apps.contacts` | 16 | PASS | Contact resolution across channels |
| **Total Test Suite** | **239** | **PASS** | **0 Failures / 0 Errors across entire codebase** |

---

## 8. Remaining Limitations & Next Steps

1. **Knowledge Base & RAG (Step 7):** Business instructions currently provide static text context. Dynamic RAG retrieval against uploaded documents, product catalogs, and embeddings will be developed in Step 7.
2. **Additional Providers:** Provider architecture is ready for Anthropic Claude and Google Gemini providers via `BaseAIProvider`.
