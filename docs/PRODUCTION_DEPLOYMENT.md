# SocialReach AI — Knowledge Base Production Deployment Guide

## 1. PostgreSQL & pgvector Setup

In production Linux / Docker deployments (e.g., Ubuntu 22.04 / 24.04), install and enable the PostgreSQL vector extension:

```bash
# 1. Install pgvector for your PostgreSQL version (e.g. pg 16)
sudo apt-get install -y postgresql-16-pgvector

# 2. Enable extension in the socialreach_ai database
sudo -u postgres psql -d socialreach_ai -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

Verify in Django shell:
```bash
python manage.py shell -c "from apps.knowledge_base.services.vector_store import VectorStore; print(VectorStore.get_vector_engine_status())"
```
Output:
```json
{"has_pgvector": true, "expected_dimension": 1536, "embedding_model": "text-embedding-3-small", "active_mode": "pgvector_native"}
```

---

## 2. HNSW Cosine Index Creation

Once the vector column is populated and pgvector is active, create an HNSW cosine index for sub-millisecond retrieval across millions of chunks:

```bash
python manage.py shell -c "from apps.knowledge_base.services.vector_store import VectorStore; print(VectorStore.create_vector_index_if_supported('hnsw'))"
```

The helper executes:
```sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_knowledge_chunk_vector_hnsw
ON knowledge_base_knowledgechunk
USING hnsw (embedding_vector vector_cosine_ops)
WITH (m = 16, ef_construction = 64);
```

---

## 3. Celery & Redis Worker Configuration

Document extraction, chunking, and embedding generation execute asynchronously in background workers:

```bash
# Start Celery worker
celery -A config worker --loglevel=info --concurrency=4 -Q default,indexing

# Start Celery beat for recurring search log retention purges
celery -A config beat --loglevel=info
```

If Celery/Redis is temporarily unavailable during staging or local development, tasks gracefully execute synchronously or are queued in Redis when connectivity restores.

---

## 4. Environment Variables Checklist

Ensure the following variables are configured in `.env`:
```env
# OpenAI Embeddings
OPENAI_API_KEY=sk-proj-...
EMBEDDING_MODEL=text-embedding-3-small

# Vector Engine Settings
RAG_ALLOW_PYTHON_FALLBACK=True   # Set False in high-scale production
KB_MAX_SOURCES_PER_BUSINESS=50
KB_MAX_DOCUMENTS_PER_BUSINESS=25
KB_MAX_WEBSITES_PER_BUSINESS=5
KB_MAX_CHUNKS_PER_BUSINESS=5000
```
