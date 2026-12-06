# SocialReach AI — AI Intelligence Engine Reference Manual

## 1. System Overview

The **AI Intelligence Engine** is a centralized, multi-tenant AI copilot and automation layer for SocialReach AI. It powers intent classification, sentiment analysis, language detection, contextual response suggestions, conversation summarization, and autonomous auto-replies across all connected social communication channels:

- **WhatsApp Business Cloud API**
- **Facebook Messenger**
- **Instagram Professional / Direct Messages**

---

## 2. Cryptographic Architecture & Key Management

### Fernet Specification & Authentic Construction
All sensitive API keys (including business-specific OpenAI API keys) and OAuth tokens are encrypted at rest using **Fernet symmetric authenticated encryption**:

- **Symmetric Cipher:** **AES-128** in Cipher Block Chaining (**CBC**) mode with **PKCS7** padding.
- **Message Authentication:** **HMAC-SHA256** computed over the full ciphertext, initialization vector, and timestamp to provide authenticated cryptography and tamper prevention.
- **Master Secret (`FIELD_ENCRYPTION_KEY`):** A 256-bit (32-byte) URL-safe base64-encoded secret key.
  - First 128 bits (16 bytes): HMAC-SHA256 signing subkey.
  - Second 128 bits (16 bytes): AES-128-CBC encryption subkey.
  - *Cryptographic Note:* While the master key is 256 bits in length, the underlying block cipher is strictly AES-128, not AES-256.
- **Initialization Vector (IV):** 128-bit cryptographically secure pseudorandom value generated per operation via `os.urandom()`.
- **Timestamp:** 64-bit big-endian unsigned integer capturing encryption time for freshness and lifetime verification.
- **Zero Exposure Guarantee:** API credentials are never exposed in HTML templates, JavaScript bundles, REST API responses, application logs, or unhandled exception traces.

---

## 3. Modular Provider Architecture

The AI layer is abstracted behind `BaseAIProvider` located in `apps/ai_assistant/providers/base.py`, allowing alternative LLM providers (Anthropic Claude, Google Gemini, DeepSeek, local vLLM) to be added without modifying the core business logic.

### `OpenAIProvider` (`apps/ai_assistant/providers/openai_provider.py`)
- **Default Model:** `gpt-4o-mini` (configurable globally via `AI_DEFAULT_MODEL` or per-tenant in `BusinessAISettings`).
- **Resilience & Timeout:** Configured with `timeout=30s` and exponential backoff retry.
- **Categorized Exceptions (`OpenAIProviderError`):**
  - `AUTH_ERROR`: Invalid or unauthorized API key.
  - `TIMEOUT`: Request timed out.
  - `RATE_LIMIT`: Provider 429 quota/rate limit exceeded.
  - `UNAVAILABLE`: Remote connection dropped or service down.
  - `INVALID_MODEL`: Model name unrecognized or deprecated.
  - `MALFORMED_RESPONSE`: Invalid JSON or corrupt payload.
- **Heuristic Fallback (`_heuristic_analysis`):** Offline classifier used when OpenAI is unreachable. Classifies intent (e.g. `PRICE_INQUIRY`, `DELIVERY_INQUIRY`), sentiment (`URGENT`, `NEGATIVE`, `POSITIVE`), and language (`en`, `bn`, `bn-en`). **Strict Guardrail: Heuristic fallback NEVER fabricates or guesses customer answers.**

---

## 4. Multi-Tenant Business Configuration (`BusinessAISettings`)

Every business maintains an independent, tenant-isolated AI configuration in PostgreSQL:

| Setting Field | Default | Description |
|---|---|---|
| `is_enabled` | `True` | Master toggle for all AI processing |
| `auto_reply_enabled` | **`False`** | **Strictly opt-in.** Automated replies are disabled by default |
| `assistant_name` | `'SocialReach AI'` | Persona name used by the AI assistant |
| `business_display_name` | `business.name` | Store / brand identity |
| `default_language` | `'en'` | Primary operational language |
| `supported_languages` | `['en', 'bn', 'bn-en']` | Supported customer languages |
| `communication_tone` | `'FRIENDLY'` | `FORMAL`, `FRIENDLY`, `PROFESSIONAL`, `CONVERSATIONAL`, `CUSTOM` |
| `response_length` | `'CONCISE'` | `CONCISE` (1-2 sentences), `STANDARD`, `DETAILED` |
| `confidence_threshold` | `0.70` | Minimum score required to suggest or send answers |
| `fallback_response` | Configured text | Safe response when confidence is low or service unavailable |
| `restricted_topics` | Configurable list | Topics AI must never discuss (e.g. refund guarantees, lawsuits) |
| `escalation_keywords` | Configurable list | Words triggering immediate human handover (`manager`, `fraud`) |
| `api_key_encrypted` | `""` | Optional tenant-supplied custom OpenAI key (Fernet encrypted) |

---

## 5. Confidence Scoring & Response Validation

The system evaluates raw LLM completions through `AIResponseValidator` (`apps/ai_assistant/services/response_validator.py`), yielding a structured `ValidationResult`:

```python
@dataclass
class ValidationResult:
    is_valid: bool                     # Passes safety and threshold checks
    validated_text: str               # Cleansed text or safe fallback
    failure_reason: Optional[str]     # Diagnostic failure reason if rejected
    model_reported_confidence: float  # LLM finish reason / self-reported score
    validation_passed: bool           # Non-empty, no leak, no restricted topics
    has_supporting_context: bool      # Business instructions / RAG context available
    can_auto_send: bool               # Final composite automatic-dispatch decision
```

### Key Safety Principles:
1. **Model Confidence is not Truth:** A high self-reported score does not bypass restricted topic filters or safety validation.
2. **Low Confidence Suppression:** If `confidence < threshold`, `can_auto_send` is set to `False` and `ai_settings.fallback_response` is presented.
3. **Prompt Leakage Prevention:** Responses containing system instruction markers are rejected.
4. **Restricted Topics:** Any response touching restricted topics is rejected and substituted with the fallback response.

---

## 6. Concurrency, Locking & Messaging Policy Compliance

### Concurrency & Duplicate Prevention:
- **`select_for_update()`:** Locks the `AIConversationState` record during message ingestion to prevent race conditions from duplicate webhook deliveries.
- **Idempotency Guard:** If an `AIMessageAnalysis` already exists for the message ID, reprocessing is skipped.
- **Outbound Duplicate Check:** Before an automated reply is sent, the engine checks if any outbound message has already been sent in the conversation since the inbound message timestamp.

### Messaging Policy Compliance:
All automated replies pass through existing channel dispatch services:
- **WhatsApp:** Enforces 24-hour customer service window (`SESSION_WINDOW_HOURS = 24`).
- **Facebook Messenger:** Enforces Meta 24-hour standard care window or Click-to-Messenger extended ad referral window (up to 7 days / 168 hours).
- **Instagram:** Enforces 24-hour messaging window or Click-to-Direct extended ad referral window.

---

## 7. Telemetry, Cost Calculation & Feedback Governance

1. **Token Cost Calculator (`calculate_estimated_cost`):**
   - Real-time USD cost computation based on prompt and completion token counts per model.
   - Persisted on each `AIUsageLog` in the `cost_usd` column.
2. **Agent Feedback (`AIFeedback`):**
   - Captures human agent ratings (`HELPFUL`, `UNHELPFUL`, `EDITED`), manual corrections, and comments directly from the Unified Inbox.
3. **Super Admin Telemetry (`/superadmin/ai/`):**
   - Platform-wide token consumption, cumulative costs, success rates, tenant breakdown, and failed request logs.
