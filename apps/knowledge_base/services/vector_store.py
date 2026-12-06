"""
Vector Store Service for SocialReach AI Knowledge Base.
Provides dual-mode vector search (native PostgreSQL pgvector when extension exists,
with Python/Numpy cosine similarity fallback when unavailable).
Guarantees strict multi-tenant isolation by always filtering by business and source status.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.db import connection, transaction
from apps.knowledge_base.models import KnowledgeChunk, KnowledgeSource

logger = logging.getLogger(__name__)

EXPECTED_EMBEDDING_DIMENSION = 1536
EXPECTED_EMBEDDING_MODEL = 'text-embedding-3-small'


class VectorStore:
    """Manages vector storage, dimension validation, and cosine similarity retrieval."""

    _pgvector_available: Optional[bool] = None

    @classmethod
    def is_pgvector_available(cls) -> bool:
        """Checks if PostgreSQL 'vector' extension is installed and active in database."""
        if cls._pgvector_available is not None:
            return cls._pgvector_available

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM pg_extension WHERE extname = 'vector';"
                )
                row = cursor.fetchone()
                cls._pgvector_available = bool(row)
        except Exception as exc:
            logger.debug("Failed to query pg_extension: %s", exc)
            cls._pgvector_available = False

        return cls._pgvector_available

    @classmethod
    def get_vector_engine_status(cls) -> Dict[str, Any]:
        """
        Returns diagnostic information on vector engine availability, active mode,
        and dimension configuration.
        """
        pg_avail = cls.is_pgvector_available()
        allow_fallback = getattr(settings, 'RAG_ALLOW_PYTHON_FALLBACK', True)
        is_production = getattr(settings, 'ENVIRONMENT', 'development') == 'production' and not getattr(settings, 'DEBUG', True)

        status = {
            'has_pgvector': pg_avail,
            'pgvector_installed': pg_avail,
            'mode': 'pgvector' if pg_avail else 'python_cosine',
            'active_mode': 'pgvector' if pg_avail else 'python_cosine',
            'expected_dimension': EXPECTED_EMBEDDING_DIMENSION,
            'expected_model': EXPECTED_EMBEDDING_MODEL,
            'embedding_model': EXPECTED_EMBEDDING_MODEL,
            'fallback_allowed': allow_fallback,
            'is_production': is_production,
            'warning': None,
        }

        if not pg_avail:
            if is_production and not allow_fallback:
                status['warning'] = "CRITICAL: pgvector extension is missing in production and fallback is disabled."
            else:
                status['warning'] = "PostgreSQL pgvector extension is not installed. Operating in Python cosine similarity mode."

        return status

    @classmethod
    def create_vector_index_if_supported(cls) -> bool:
        """
        Creates an HNSW index on chunk embeddings if PostgreSQL pgvector extension is available.
        Returns True if index was successfully created or already exists.
        """
        if not cls.is_pgvector_available():
            return False

        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    CREATE INDEX IF NOT EXISTS kb_chunk_embedding_hnsw_idx
                    ON knowledge_base_knowledgechunk
                    USING hnsw ((embedding_vector::vector) vector_cosine_ops);
                """)
            logger.info("pgvector HNSW index verified/created successfully.")
            return True
        except Exception as exc:
            logger.warning("Could not create pgvector HNSW index: %s", exc)
            return False

    @staticmethod
    def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
        """
        Computes cosine similarity between two 1D vectors.
        Vectors produced by EmbeddingService are already L2 normalized,
        so dot product equals cosine similarity.
        """
        if not vec1 or not vec2 or len(vec1) != len(vec2):
            return 0.0

        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        return max(-1.0, min(1.0, float(dot_product)))

    @classmethod
    def search(
        cls,
        business,
        query_vector: List[float],
        top_k: int = 4,
        min_score: float = 0.65,
        source_type: Optional[str] = None,
    ) -> List[Tuple[KnowledgeChunk, float]]:
        """
        Performs tenant-isolated vector search for the top matching chunks.
        Validates vector dimensions to prevent mixing incompatible embedding models.
        Returns list of (KnowledgeChunk, similarity_score) sorted descending by score.
        """
        if not business or not query_vector:
            return []

        # Validate query vector dimension to prevent mixing incompatible models
        if len(query_vector) != EXPECTED_EMBEDDING_DIMENSION:
            raise ValueError(
                f"Incompatible query vector dimension {len(query_vector)}. "
                f"Expected {EXPECTED_EMBEDDING_DIMENSION} for {EXPECTED_EMBEDDING_MODEL}."
            )

        # Check production pgvector requirement
        engine_status = cls.get_vector_engine_status()
        if not engine_status['pgvector_installed']:
            if engine_status['is_production'] and not engine_status['fallback_allowed']:
                raise RuntimeError(
                    "PostgreSQL pgvector extension is required in production. "
                    "Python fallback is explicitly disabled."
                )
            logger.debug(
                "Vector search using Python cosine fallback for business #%s",
                getattr(business, 'pk', None)
            )

        # 1. Native pgvector search when available
        if cls.is_pgvector_available():
            try:
                return cls._search_pgvector(
                    business=business,
                    query_vector=query_vector,
                    top_k=top_k,
                    min_score=min_score,
                    source_type=source_type,
                )
            except Exception as exc:
                logger.warning("Native pgvector search failed (%s), falling back to Python search: %s", exc, exc)

        # 2. Python cosine similarity fallback
        return cls._search_python(
            business=business,
            query_vector=query_vector,
            top_k=top_k,
            min_score=min_score,
            source_type=source_type,
        )

    @classmethod
    def _search_python(
        cls,
        business,
        query_vector: List[float],
        top_k: int = 4,
        min_score: float = 0.65,
        source_type: Optional[str] = None,
    ) -> List[Tuple[KnowledgeChunk, float]]:
        """
        Fallback search computing cosine similarity in Python over tenant's active chunks.
        Strictly enforces tenant isolation and excludes inactive/failed sources.
        """
        qs = KnowledgeChunk.objects.filter(
            business=business,
            is_active=True,
            source__is_active=True,
            source__status=KnowledgeSource.Status.INDEXED,
        ).select_related('source', 'document')

        if source_type:
            qs = qs.filter(source_type=source_type)

        scored_chunks: List[Tuple[KnowledgeChunk, float]] = []

        for chunk in qs:
            emb = chunk.embedding_vector
            if not emb or not isinstance(emb, list) or len(emb) != len(query_vector):
                continue
            score = cls.cosine_similarity(query_vector, emb)
            # min_score <= 0.0 means no relevance threshold (include all); otherwise filter
            if min_score <= 0.0 or score >= min_score:
                scored_chunks.append((chunk, score))

        # Sort descending by score
        scored_chunks.sort(key=lambda x: x[1], reverse=True)
        return scored_chunks[:top_k]

    @classmethod
    def _search_pgvector(
        cls,
        business,
        query_vector: List[float],
        top_k: int = 4,
        min_score: float = 0.65,
        source_type: Optional[str] = None,
    ) -> List[Tuple[KnowledgeChunk, float]]:
        """
        Native pgvector cosine distance search.
        Enforces tenant isolation and active source status in SQL query.
        """
        # Formatted string for pgvector: '[0.1, 0.2, ...]'
        vector_str = "[" + ",".join(str(f) for f in query_vector) + "]"
        max_distance = 1.0 - min_score

        sql = """
            SELECT c.id, (c.embedding_vector::vector <=> %s::vector) AS distance
            FROM knowledge_base_knowledgechunk c
            INNER JOIN knowledge_base_knowledgesource s ON c.source_id = s.id
            WHERE c.business_id = %s
              AND c.is_active = TRUE
              AND s.is_active = TRUE
              AND s.status = 'INDEXED'
        """
        params = [vector_str, business.pk]

        if source_type:
            sql += " AND c.source_type = %s"
            params.append(source_type)

        if min_score > 0.0:
            sql += " AND (c.embedding_vector::vector <=> %s::vector) <= %s"
            params.extend([vector_str, max_distance])

        sql += " ORDER BY distance ASC LIMIT %s;"
        params.append(top_k)

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        if not rows:
            return []

        chunk_ids = [r[0] for r in rows]
        id_to_score = {r[0]: max(0.0, 1.0 - float(r[1])) for r in rows}

        chunks_map = {
            c.pk: c
            for c in KnowledgeChunk.objects.filter(id__in=chunk_ids).select_related('source', 'document')
        }

        results = []
        for cid in chunk_ids:
            if cid in chunks_map:
                results.append((chunks_map[cid], id_to_score[cid]))

        return results
