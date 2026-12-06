# SocialReach AI — Knowledge Base & RAG Architecture Guide

## 1. Executive Overview

SocialReach AI incorporates an enterprise-grade Knowledge Base (KB) and Retrieval-Augmented Generation (RAG) engine designed specifically for multi-tenant conversational commerce, customer support, and sales automation.

The architecture ensures:
1. **Multi-Tenant Data Isolation**: Absolute database-level separation of vector embeddings, raw documents, and extracted text.
2. **Dual Vector Search Modes**: Seamless PostgreSQL `pgvector` indexing in production environments with robust Python/NumPy cosine distance fallback in local or constrained development environments.
3. **Indirect Prompt Injection Defense**: Structural isolation of untrusted external content using sanitized XML delimiters, system prompt constraints, and strict factuality rules.
4. **Answer Grounding & Hallucination Prevention**: Real-time evaluation of LLM answers against retrieved chunks with confidence scoring and automated human handover.
5. **Cost & Quota Governance**: Tenant-level subscription enforcement for documents, storage, websites, and vector chunks.

---

## 2. High-Level Architecture Diagram

```mermaid
flowchart TD
    subgraph Ingestion Pipeline
        Upload["File Upload (PDF, DOCX, XLSX, CSV, TXT, MD)"] --> Extractor["TextExtractor (Zip-bomb & Null-byte Safe)"]
        WebInput["Website Import URL"] --> SSRF["WebsiteImporter (SSRF Hardened)"]
        SSRF --> Extractor
        ManualInput["FAQ / Product / Policy / Note"] --> Chunker["Semantic TextChunker"]
        Extractor --> Chunker
        Chunker --> Embedder["EmbeddingService (OpenAI text-embedding-3-small)"]
        Embedder --> VectorStore["VectorStore (1536-dim)"]
    end

    subgraph Vector Storage
        VectorStore --> PGVector[("PostgreSQL pgvector / HNSW Index")]
        VectorStore -. Fallback .-> NumPyStore["NumPy In-Memory Cosine Engine"]
    end

    subgraph RAG & Inference Pipeline
        Query["Customer Query (Inbox / Social)"] --> RAGEngine["RAGEngine (PII Masked)"]
        RAGEngine --> VectorStore
        VectorStore --> Deduplication["Chunk Deduplicator"]
        Deduplication --> ContextBlock["Sanitized Context Block (<business_knowledge>)"]
        ContextBlock --> PromptBuilder["AIPromptBuilder (Injection Defenses)"]
        PromptBuilder --> LLM["LLM (GPT-4o-mini / Gemini / Claude)"]
        LLM --> Grounding["GroundingEvaluator (Confidence & Hallucination Check)"]
        Grounding -->|Safe / High Confidence| AutoReply["Autonomous Social Reply"]
        Grounding -->|Partially Grounded / Low| InboxSuggestion["Inbox Suggestion / Human Handover"]
    end
```

---

## 3. Data Models & Relationships

- **KnowledgeSource**: The top-level catalog entry representing a document, website crawl, FAQ item, or product catalog. Holds processing status (`DRAFT`, `PROCESSING`, `INDEXED`, `FAILED`), chunk counts, and total token usage.
- **KnowledgeDocument**: Attached to `KnowledgeSource` when created via file upload. Tracks original file name, MIME type, file size bytes, extracted raw text, and page count.
- **KnowledgeItem**: Stores structured entities (FAQs, Products, Services, Policies). Each item maintains its own `to_rag_text()` serialization.
- **KnowledgeChunk**: The atomic retrieval unit containing:
  - `business`: Foreign key to `Business` tenant.
  - `source`: Foreign key to `KnowledgeSource`.
  - `item`: Nullable foreign key to `KnowledgeItem` (ensures isolated reindexing).
  - `document`: Nullable foreign key to `KnowledgeDocument`.
  - `content`: Extracted text segment.
  - `content_hash`: SHA-256 hash for deduplication.
  - `embedding_vector`: 1536-dimensional float vector.
- **KnowledgeIndexingJob**: Auditable log of Celery background jobs tracking status, tokens consumed, cost in USD, and duration.
- **KnowledgeSearchLog**: Telemetry recording customer queries (PII masked), latency, citations, and top similarity scores.
- **KnowledgeSettings**: Per-business tuning for chunk size, chunk overlap, relevance threshold, top-k chunks, and upload size limits.

---

## 4. Multi-Tenant Isolation Enforcement

Isolation is enforced across all architectural layers:
1. **Storage Layer**: Uploaded files reside at `media/knowledge_base/business_<id>/<sha256_hash>.<ext>`.
2. **Database Queries**: Every ORM query and raw SQL vector query includes `WHERE business_id = %s`.
3. **Chunk Filtering**: Cross-tenant IDs supplied in API requests or URLs raise `Http404` or `PermissionDenied`.
4. **Vector Retrieval**: Vector cosine searches filter by tenant ID and source active status inside the database engine before computing distance metrics.
