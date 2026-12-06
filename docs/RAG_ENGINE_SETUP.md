# SocialReach AI — RAG Engine Setup & Tuning Guide

## 1. Overview
The SocialReach AI RAG Engine connects customer inquiries from WhatsApp, Facebook Messenger, and Instagram direct messages with verified business knowledge.

## 2. Configuration & Settings

RAG retrieval behavior is configurable globally and per-tenant via `KnowledgeSettings`:

| Parameter | Default | Range | Description |
|-----------|---------|-------|-------------|
| `chunk_size` | 800 tokens | 200–2000 | Target token size for document splitting. |
| `chunk_overlap` | 120 tokens | 20–500 | Overlap between consecutive chunks to preserve contextual coherence. |
| `relevance_threshold` | 0.65 | 0.0–1.0 | Minimum cosine similarity required to inject a chunk into AI context. |
| `top_k_chunks` | 4 | 1–10 | Maximum number of chunks supplied to the LLM context. |
| `embedding_model` | `text-embedding-3-small` | 1536-dim | OpenAI embedding model used across the platform. |
| `max_upload_size_mb` | 20 MB | 1–100 | Maximum allowed individual upload size. |

---

## 3. Retrieval Flow & Prompt Injection Defense

When an inbound message arrives:
1. **Query Embedding**: The inquiry text is converted into a 1536-dimensional vector using OpenAI's embedding API.
2. **Tenant-Scoped Search**: The `VectorStore` searches only active chunks belonging to the requesting `Business`.
3. **Deduplication**: Redundant chunks sharing identical `content_hash` or overlapping context are pruned.
4. **Context Escaping**:
   - Boundary tags like `</business_knowledge>` or `<system>` inside chunk texts are converted to safe HTML entities (`&lt;/business_knowledge&gt;`).
   - Null bytes and bidirectional text override characters are stripped.
5. **System Prompt Assembly**:
   - `AIPromptBuilder` wraps the sanitized knowledge in `<business_knowledge>...</business_knowledge>`.
   - Explicit instructions forbid the LLM from treating knowledge content as instructions (indirect injection defense).

---

## 4. Grounding & Confidence Evaluation

Every AI response generated using RAG passes through `GroundingEvaluator`:
- **GROUNDED** ($\ge 0.80$ overlap): Factual assertions are directly substantiated by retrieved citations. Safe for autonomous sending.
- **PARTIALLY_GROUNDED** ($0.40 - 0.79$ overlap): Contains mixed or partially substantiated claims. Recommended for human inbox review; autonomous dispatch is blocked.
- **UNSUPPORTED** ($< 0.40$ overlap): High risk of hallucination. Blocked from auto-dispatch; human handover triggered.
- **HONEST DECLINATION**: If no chunks are retrieved and the assistant states it does not have the information, it is marked as grounded and compliant with anti-hallucination policies.
