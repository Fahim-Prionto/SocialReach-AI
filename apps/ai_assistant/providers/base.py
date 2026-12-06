"""
Abstract base classes and dataclasses for AI providers.
Allows seamless addition of other LLM providers (Anthropic, Gemini, local models)
without altering business service logic.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class AICompletionResult:
    """Standardized output from text completion / reply generation."""
    content: str
    confidence_score: float = 0.85
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    model: str = ''
    latency_ms: int = 0
    raw_response: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content


@dataclass
class AIAnalysisResult:
    """Standardized output from intent, sentiment, and language classification."""
    intent: str = 'GENERAL_INQUIRY'
    intent_confidence: float = 0.85
    sentiment: str = 'NEUTRAL'  # POSITIVE, NEUTRAL, NEGATIVE, URGENT
    language: str = 'en'        # en, bn, bn-en, etc.
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    raw_response: dict[str, Any] = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        return self.intent_confidence


@dataclass
class AISummaryResult:
    """Standardized output from conversation summarization."""
    summary: str = ''
    main_question: str = ''
    previous_issues: str = ''
    commitments_made: str = ''
    current_status: str = ''
    recommended_action: str = ''
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0


class BaseAIProvider(ABC):
    """Abstract interface that all LLM backends must implement."""

    @abstractmethod
    def generate_reply(
        self,
        system_prompt: str,
        conversation_history: list[dict[str, str]],
        user_message: str,
        temperature: float = 0.4,
        max_tokens: int = 350,
    ) -> AICompletionResult:
        """Generates an intelligent contextual reply."""
        pass

    @abstractmethod
    def analyze_message(
        self,
        message_text: str,
        context: Optional[dict[str, Any]] = None,
    ) -> AIAnalysisResult:
        """Classifies intent, sentiment, and language of a single message."""
        pass

    @abstractmethod
    def summarize_conversation(
        self,
        messages: list[dict[str, str]],
        business_context: Optional[str] = None,
    ) -> AISummaryResult:
        """Synthesizes a structured summary of the conversation thread."""
        pass
