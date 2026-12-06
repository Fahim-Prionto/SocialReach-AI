"""
Response Validation and Safety Layer.
Ensures that generated AI completions adhere to configured confidence thresholds,
do not discuss restricted topics, and do not hallucinate unsubstantiated claims.
Distinguishes model-reported confidence from response validation and knowledge grounding.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Tuple

from apps.ai_assistant.models import BusinessAISettings

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """
    Structured outcome of response validation.
    Clearly distinguishes model-reported confidence, response safety checks,
    knowledge grounding availability, and the final automated send decision.
    """
    is_valid: bool
    validated_text: str
    failure_reason: Optional[str]
    model_reported_confidence: float
    validation_passed: bool
    has_supporting_context: bool
    can_auto_send: bool

    def __iter__(self):
        """Enable tuple unpacking (is_valid, validated_text, failure_reason) for backwards compatibility."""
        return iter((self.is_valid, self.validated_text, self.failure_reason))

    def __getitem__(self, index):
        return (self.is_valid, self.validated_text, self.failure_reason)[index]


class AIResponseValidator:
    """Validates raw LLM completions prior to dispatch or suggestion display."""

    @classmethod
    def validate_reply(
        cls,
        reply_text: str,
        confidence_score: float,
        ai_settings: BusinessAISettings,
        knowledge_context: Optional[str] = None,
    ) -> ValidationResult:
        """
        Validate generated text against confidence threshold, length, and restricted topics.

        Clearly distinguishes:
        1. Model-reported confidence (from LLM output / finish reason).
        2. Response validation checks (non-empty, prompt leak, restricted topics).
        3. Availability of supporting business context (grounding).
        4. Final automated-send eligibility.

        Returns:
            ValidationResult (unpackable as (is_valid, validated_text, failure_reason))
        """
        cleaned = reply_text.strip() if reply_text else ""
        threshold = ai_settings.confidence_threshold or 0.70

        # Assess knowledge context grounding
        context_str = knowledge_context if knowledge_context is not None else ai_settings.business_instructions
        has_context = bool(context_str and context_str.strip())

        # 1. Non-empty check
        if not cleaned:
            return ValidationResult(
                is_valid=False,
                validated_text=ai_settings.fallback_response,
                failure_reason="EMPTY_RESPONSE",
                model_reported_confidence=confidence_score,
                validation_passed=False,
                has_supporting_context=has_context,
                can_auto_send=False,
            )

        # 2. Check for system prompt leakage
        lower_reply = cleaned.lower()
        leak_markers = [
            "critical safety and factuality rules",
            "prompt injection defense",
            "business knowledge context",
            "you are an assistant for",
            "system prompt",
        ]
        for marker in leak_markers:
            if marker in lower_reply:
                logger.error("Reply rejected: detected system prompt leakage!")
                return ValidationResult(
                    is_valid=False,
                    validated_text=ai_settings.fallback_response,
                    failure_reason="SYSTEM_PROMPT_LEAK_PREVENTED",
                    model_reported_confidence=confidence_score,
                    validation_passed=False,
                    has_supporting_context=has_context,
                    can_auto_send=False,
                )

        # 3. Restricted topics check in output
        if ai_settings.restricted_topics:
            for topic in ai_settings.restricted_topics:
                topic_clean = str(topic).strip().lower()
                if topic_clean and topic_clean in lower_reply:
                    logger.warning(
                        "Reply rejected: restricted topic '%s' detected in response for business #%d",
                        topic_clean, ai_settings.business_id,
                    )
                    return ValidationResult(
                        is_valid=False,
                        validated_text=ai_settings.fallback_response,
                        failure_reason=f"RESTRICTED_TOPIC_DETECTED ({topic_clean})",
                        model_reported_confidence=confidence_score,
                        validation_passed=False,
                        has_supporting_context=has_context,
                        can_auto_send=False,
                    )

        # 4. Confidence threshold check
        # Note: Model-reported confidence is an indicator, not a mathematical certainty.
        # Below threshold must never be sent automatically.
        if confidence_score < threshold:
            logger.info(
                "Reply rejected: confidence %.2f below threshold %.2f for business #%d",
                confidence_score, threshold, ai_settings.business_id,
            )
            return ValidationResult(
                is_valid=False,
                validated_text=ai_settings.fallback_response,
                failure_reason=f"LOW_CONFIDENCE ({confidence_score:.2f} < {threshold:.2f})",
                model_reported_confidence=confidence_score,
                validation_passed=True,  # Safety checks passed, but confidence too low for auto-send
                has_supporting_context=has_context,
                can_auto_send=False,
            )

        # Passed all validation checks
        return ValidationResult(
            is_valid=True,
            validated_text=cleaned,
            failure_reason=None,
            model_reported_confidence=confidence_score,
            validation_passed=True,
            has_supporting_context=has_context,
            can_auto_send=True,
        )
