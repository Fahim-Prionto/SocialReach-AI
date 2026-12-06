"""
Embedding Service for SocialReach AI Knowledge Base.
Generates 1536-dimensional vector embeddings using OpenAI's text-embedding-3-small model.
Supports batching, token telemetry, cost calculation, and deterministic offline mock fallback.
"""
from __future__ import annotations

import hashlib
import logging
import math
from typing import List, Optional, Tuple

from django.conf import settings
from apps.ai_assistant.models import BusinessAISettings, AIUsageLog

logger = logging.getLogger(__name__)

# Default model and configuration
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSION = 1536
BATCH_SIZE = 50
# Pricing: $0.02 per 1,000,000 tokens ($0.00000002 per token)
EMBEDDING_PRICE_PER_TOKEN = 0.00000002


class EmbeddingService:
    """Handles generating vector embeddings for text chunks."""

    def __init__(self, business=None, model: str = DEFAULT_EMBEDDING_MODEL):
        self.business = business
        self.model = model
        self.api_key = self._resolve_api_key()

    def _resolve_api_key(self) -> str:
        if self.business:
            try:
                ai_settings = BusinessAISettings.get_for_business(self.business)
                key = ai_settings.get_api_key()
                if key:
                    return key
            except Exception as exc:
                logger.debug("Could not resolve business AI settings API key: %s", exc)
        return getattr(settings, 'OPENAI_API_KEY', '')

    @staticmethod
    def compute_content_hash(text: str) -> str:
        """Returns SHA256 hex digest of normalized text."""
        return hashlib.sha256(text.strip().encode('utf-8')).hexdigest()

    @staticmethod
    def count_tokens(text: str) -> int:
        """Counts tokens using tiktoken cl100k_base or fallback heuristic."""
        try:
            import tiktoken
            encoding = tiktoken.get_encoding("cl100k_base")
            return len(encoding.encode(text))
        except Exception:
            # Fallback heuristic: ~4 characters per token
            return max(1, len(text) // 4)

    @staticmethod
    def normalize_vector(vec: List[float]) -> List[float]:
        """L2 normalizes a vector."""
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0:
            return vec
        return [x / norm for x in vec]

    def _generate_mock_embedding(self, text: str) -> List[float]:
        """
        Generates a deterministic 1536-dimensional unit vector from text hash.
        Used for offline testing, local development, or when no API key is available.
        """
        h = hashlib.sha256(text.encode('utf-8')).digest()
        # Seed 1536 floats pseudo-deterministically from the hash bytes
        vec = []
        for i in range(EMBEDDING_DIMENSION):
            byte_val = h[i % len(h)]
            # Generate deterministic pseudo-random float between -1.0 and 1.0
            val = math.sin(byte_val * 137.0 + i * 0.05)
            vec.append(val)
        return self.normalize_vector(vec)

    def get_embedding(self, text: str) -> Tuple[List[float], int, float]:
        """
        Generates embedding for a single string.
        Returns: (embedding_vector, token_count, cost_usd)
        """
        results = self.get_embeddings_batch([text])
        if results:
            vec, tokens, cost = results[0]
            return vec, tokens, cost
        fallback_vec = self._generate_mock_embedding(text)
        tokens = self.count_tokens(text)
        return fallback_vec, tokens, tokens * EMBEDDING_PRICE_PER_TOKEN

    def get_embeddings_batch(
        self, texts: List[str]
    ) -> List[Tuple[List[float], int, float]]:
        """
        Generates embeddings for a batch of strings.
        Returns list of tuples: (embedding_vector, token_count, cost_usd)
        """
        if not texts:
            return []

        # If no real API key or in testing mode, return deterministic mock embeddings
        api_key = self.api_key.strip() if self.api_key else ""
        if not api_key or api_key.startswith("test-") or getattr(settings, 'TESTING', False):
            results = []
            for t in texts:
                tok = self.count_tokens(t)
                cost = tok * EMBEDDING_PRICE_PER_TOKEN
                results.append((self._generate_mock_embedding(t), tok, cost))
            return results

        # Process via OpenAI in batches
        all_results = []
        try:
            import openai
            client = openai.OpenAI(api_key=api_key, timeout=30.0)

            for i in range(0, len(texts), BATCH_SIZE):
                batch = texts[i : i + BATCH_SIZE]
                cleaned_batch = [t.replace("\n", " ").strip() or "empty" for t in batch]

                response = client.embeddings.create(
                    input=cleaned_batch,
                    model=self.model,
                )

                total_tokens = getattr(response.usage, 'total_tokens', sum(self.count_tokens(t) for t in batch))
                tokens_per_item = max(1, total_tokens // len(batch))
                cost_per_item = tokens_per_item * EMBEDDING_PRICE_PER_TOKEN

                for item in response.data:
                    vec = self.normalize_vector(item.embedding)
                    all_results.append((vec, tokens_per_item, cost_per_item))

            # Telemetry logging if business is attached
            if self.business and all_results:
                total_tokens = sum(r[1] for r in all_results)
                try:
                    AIUsageLog.objects.create(
                        business=self.business,
                        action_type='EMBEDDING',
                        model_name=self.model,
                        total_tokens=total_tokens,
                        prompt_tokens=total_tokens,
                        completion_tokens=0,
                        latency_ms=0,
                        is_success=True,
                    )
                except Exception as log_exc:
                    logger.debug("Could not record embedding AIUsageLog: %s", log_exc)

            return all_results

        except Exception as exc:
            logger.warning("OpenAI Embedding generation failed, falling back to mock: %s", exc)
            fallback_results = []
            for t in texts:
                tok = self.count_tokens(t)
                fallback_results.append((self._generate_mock_embedding(t), tok, tok * EMBEDDING_PRICE_PER_TOKEN))
            return fallback_results
