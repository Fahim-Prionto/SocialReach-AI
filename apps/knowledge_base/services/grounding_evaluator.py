"""
Answer Grounding & Hallucination Evaluator for SocialReach AI.
Evaluates generated AI responses against retrieved RAG knowledge to detect
hallucinations, calculate factual grounding confidence, and decide whether
an answer is safe for autonomous dispatch or requires human handover.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Union

from django.db.models import TextChoices

logger = logging.getLogger(__name__)


class GroundingStatus(TextChoices):
    GROUNDED = 'GROUNDED', 'Fully Grounded'
    PARTIALLY_GROUNDED = 'PARTIALLY_GROUNDED', 'Partially Grounded'
    UNSUPPORTED = 'UNSUPPORTED', 'Unsupported / Hallucinated'
    CONTRADICTORY = 'CONTRADICTORY', 'Contradictory'


@dataclass
class GroundingResult:
    """Detailed evaluation result for an AI response against retrieved knowledge."""
    status: str
    confidence_score: float
    is_safe_to_suggest: bool
    is_safe_to_autosend: bool
    requires_human_handover: bool
    reasons: List[str] = field(default_factory=list)
    unsupported_claims: List[str] = field(default_factory=list)
    overlap_ratio: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            'status': self.status,
            'confidence_score': round(self.confidence_score, 2),
            'is_safe_to_suggest': self.is_safe_to_suggest,
            'is_safe_to_autosend': self.is_safe_to_autosend,
            'requires_human_handover': self.requires_human_handover,
            'reasons': self.reasons,
            'unsupported_claims': self.unsupported_claims,
            'overlap_ratio': round(self.overlap_ratio, 2),
        }


class GroundingEvaluator:
    """
    Evaluates factual consistency between generated answers and retrieved knowledge context.
    Supports English, Bengali (বাংলা), and Banglish.
    """

    # Common declination phrases indicating honest "I don't know" answers
    DECLINATION_PATTERNS = [
        r"\bi\s+(do\s+not|don't)\s+have\s+(that|this|the)\s+information\b",
        r"\bi\s+(cannot|can't)\s+find\s+information\b",
        r"\bnot\s+mentioned\s+in\s+our\s+records\b",
        r"\ba\s+team\s+member\s+will\s+follow\s+up\b",
        r"\bhuman\s+agent\s+will\s+assist\b",
        r"এই\s+মুহূর্তে\s+আমাদের\s+কাছে\s+তথ্য\s+নেই",
        r"আমাদের\s+প্রতিনিধি\s+যোগাযোগ\s+করবেন",
        r"\bamader\s+kache\s+(ei\s+)?tottho\s+nei\b",
        r"\bteam\s+member\s+jogajog\s+korbe\b",
    ]

    @classmethod
    def evaluate(
        cls,
        response_text: str,
        retrieved_chunks: Union[Sequence[str], Sequence[Any]],
        min_autosend_confidence: float = 0.80,
    ) -> GroundingResult:
        """
        Classifies grounding status and calculates confidence score.
        `retrieved_chunks` can be a list of strings or KnowledgeChunk objects.
        """
        response_text = (response_text or "").strip()
        if not response_text:
            return GroundingResult(
                status=GroundingStatus.UNSUPPORTED,
                confidence_score=0.0,
                is_safe_to_suggest=False,
                is_safe_to_autosend=False,
                requires_human_handover=True,
                reasons=["Empty response text"],
            )

        # Extract text from chunks
        chunk_texts: List[str] = []
        for c in retrieved_chunks:
            if isinstance(c, str):
                chunk_texts.append(c)
            elif hasattr(c, 'content'):
                chunk_texts.append(c.content)

        combined_knowledge = " ".join(chunk_texts).strip().lower()

        # Check if the AI properly declined due to missing info
        is_honest_declination = any(
            re.search(pat, response_text, re.IGNORECASE) for pat in cls.DECLINATION_PATTERNS
        )

        if not combined_knowledge:
            if is_honest_declination:
                return GroundingResult(
                    status=GroundingStatus.GROUNDED,
                    confidence_score=0.95,
                    is_safe_to_suggest=True,
                    is_safe_to_autosend=True,
                    requires_human_handover=False,
                    reasons=["Honest declination of missing knowledge according to guardrails"],
                    overlap_ratio=1.0,
                )
            else:
                return GroundingResult(
                    status=GroundingStatus.UNSUPPORTED,
                    confidence_score=0.10,
                    is_safe_to_suggest=False,
                    is_safe_to_autosend=False,
                    requires_human_handover=True,
                    reasons=["Answer makes claims without any supporting knowledge chunks"],
                    unsupported_claims=[response_text],
                    overlap_ratio=0.0,
                )

        # Sentence-level / claim-level grounding evaluation
        sentences = [
            s.strip() for s in re.split(r'[\.\?\!\n।]+', response_text) if len(s.strip()) > 5
        ]

        if not sentences:
            sentences = [response_text]

        supported_sentences = 0
        unsupported_claims: List[str] = []

        for sent in sentences:
            # Check individual sentence support
            sent_lower = sent.lower()
            # Tokenize meaningful words (>= 3 chars)
            words = [w for w in re.findall(r'[\w\u0980-\u09FF]+', sent_lower) if len(w) >= 3]
            if not words:
                supported_sentences += 1
                continue

            # Count words present in knowledge base
            matched_words = sum(1 for w in words if w in combined_knowledge)
            ratio = matched_words / len(words)

            if ratio >= 0.50 or any(re.search(pat, sent, re.IGNORECASE) for pat in cls.DECLINATION_PATTERNS):
                supported_sentences += 1
            else:
                unsupported_claims.append(sent)

        overlap_ratio = supported_sentences / len(sentences)

        # Status and safety decision
        if overlap_ratio >= 0.80:
            status = GroundingStatus.GROUNDED
            confidence = max(0.85, round(overlap_ratio, 2))
            is_suggest = True
            is_autosend = confidence >= min_autosend_confidence
            requires_handover = False
            reasons = ["Content is strongly grounded in retrieved knowledge"]
        elif overlap_ratio >= 0.40:
            status = GroundingStatus.PARTIALLY_GROUNDED
            confidence = round(overlap_ratio * 0.8, 2)
            is_suggest = True
            is_autosend = False
            requires_handover = True
            reasons = ["Some claims could not be fully verified against knowledge base"]
        else:
            status = GroundingStatus.UNSUPPORTED
            confidence = round(overlap_ratio * 0.5, 2)
            is_suggest = False
            is_autosend = False
            requires_handover = True
            reasons = ["Significant ungrounded assertions detected; risk of hallucination"]

        return GroundingResult(
            status=status,
            confidence_score=confidence,
            is_safe_to_suggest=is_suggest,
            is_safe_to_autosend=is_autosend,
            requires_human_handover=requires_handover,
            reasons=reasons,
            unsupported_claims=unsupported_claims,
            overlap_ratio=overlap_ratio,
        )
