"""
OpenAI Provider implementation for the AI Intelligence Engine.
Uses official openai package (>=1.0.0) with robust timeouts, exponential backoff
retries on rate limits, and structured token telemetry.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

from django.conf import settings

try:
    from openai import (
        OpenAI,
        AuthenticationError,
        APITimeoutError,
        RateLimitError,
        APIConnectionError,
        NotFoundError,
        BadRequestError,
        APIError,
    )
except ImportError:
    OpenAI = None
    AuthenticationError = APITimeoutError = RateLimitError = APIConnectionError = NotFoundError = BadRequestError = APIError = Exception


class OpenAIProviderError(Exception):
    """Normalized provider-level error for OpenAI interactions."""
    def __init__(self, message: str, category: str = 'PROVIDER_ERROR', raw_error: Optional[Exception] = None) -> None:
        super().__init__(message)
        self.message = message
        self.category = category
        self.raw_error = raw_error

    def __str__(self) -> str:
        return f"[{self.category}] {self.message}"

from apps.ai_assistant.providers.base import (
    AIAnalysisResult,
    AICompletionResult,
    AISummaryResult,
    BaseAIProvider,
)

logger = logging.getLogger(__name__)

INTENT_CATEGORIES = [
    'GENERAL_INQUIRY',
    'PRODUCT_INQUIRY',
    'SERVICE_INQUIRY',
    'PRICE_INQUIRY',
    'ORDER_INQUIRY',
    'BOOKING_INQUIRY',
    'COMPLAINT',
    'REFUND_REQUEST',
    'DELIVERY_INQUIRY',
    'PAYMENT_INQUIRY',
    'SUPPORT_REQUEST',
    'HUMAN_ASSISTANCE_REQUEST',
    'OTHER',
]

SENTIMENT_CATEGORIES = ['POSITIVE', 'NEUTRAL', 'NEGATIVE', 'URGENT']


class OpenAIProvider(BaseAIProvider):
    """
    OpenAI API backend for conversational replies, intent classification,
    sentiment analysis, and conversation summaries.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
        max_retries: Optional[int] = None,
        base_url: Optional[str] = None,
    ) -> None:
        self.api_key = api_key or getattr(settings, 'OPENAI_API_KEY', '')
        self.model = model or getattr(settings, 'AI_DEFAULT_MODEL', 'gpt-4o-mini')
        self.timeout = timeout or getattr(settings, 'AI_REQUEST_TIMEOUT', 30)
        self.max_retries = max_retries or getattr(settings, 'AI_MAX_RETRIES', 3)
        self.base_url = base_url or None
        self._client = None

    def __repr__(self) -> str:
        masked_key = f"sk-...{self.api_key[-4:]}" if self.api_key and len(self.api_key) > 8 else ("[SET]" if self.api_key else "[NONE]")
        return f"<OpenAIProvider(model='{self.model}', key={masked_key})>"

    def __str__(self) -> str:
        return f"OpenAIProvider(model='{self.model}')"

    def _get_client(self):
        """Lazily initialize the OpenAI client."""
        if self._client is None:
            if not self.api_key:
                raise OpenAIProviderError(
                    "OpenAI API key is not configured. Set OPENAI_API_KEY in .env or configure in business settings.",
                    category="AUTH_ERROR",
                )
            if OpenAI is None:
                raise OpenAIProviderError(
                    "The 'openai' Python package is required. Install with: pip install openai>=1.0.0",
                    category="PACKAGE_MISSING",
                )
            client_kwargs = {
                'api_key': self.api_key,
                'timeout': self.timeout,
                'max_retries': self.max_retries,
            }
            if self.base_url:
                client_kwargs['base_url'] = self.base_url
            self._client = OpenAI(**client_kwargs)
        return self._client

    def complete(
        self,
        prompt: str,
        system_instruction: str = '',
        temperature: float = 0.5,
        max_tokens: int = 500,
    ) -> AICompletionResult:
        """Single-turn completion helper used by Content Studio & auxiliary callers."""
        return self.generate_reply(
            system_prompt=system_instruction,
            conversation_history=[],
            user_message=prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def generate_reply(
        self,
        system_prompt: str,
        conversation_history: list[dict[str, str]],
        user_message: str,
        temperature: float = 0.4,
        max_tokens: int = 400,
    ) -> AICompletionResult:
        """
        Generate contextual reply given conversation history and system instructions.
        """
        client = self._get_client()

        messages = [{'role': 'system', 'content': system_prompt}]
        for item in conversation_history[-8:]:  # keep recent context
            role = 'assistant' if item.get('role') == 'assistant' else 'user'
            messages.append({'role': role, 'content': item.get('content', '')})
        messages.append({'role': 'user', 'content': user_message})

        start_time = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)

            choice = response.choices[0]
            content = choice.message.content or ''
            usage = response.usage

            prompt_tokens = usage.prompt_tokens if usage else 0
            completion_tokens = usage.completion_tokens if usage else 0
            total_tokens = usage.total_tokens if usage else 0

            # Confidence estimation: 0.92 for complete stops, lower if truncated
            confidence = 0.92 if choice.finish_reason == 'stop' else 0.65

            return AICompletionResult(
                content=content.strip(),
                confidence_score=confidence,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                model=self.model,
                latency_ms=elapsed_ms,
            )
        except AuthenticationError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI authentication failed (model: %s): %s", self.model, exc)
            raise OpenAIProviderError("Invalid or unauthorized OpenAI API key.", category="AUTH_ERROR", raw_error=exc) from exc
        except APITimeoutError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI request timed out after %ds (model: %s)", self.timeout, self.model)
            raise OpenAIProviderError(f"OpenAI request timed out after {self.timeout}s.", category="TIMEOUT", raw_error=exc) from exc
        except RateLimitError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI rate limit exceeded (model: %s): %s", self.model, exc)
            raise OpenAIProviderError("OpenAI rate limit exceeded. Please try again shortly.", category="RATE_LIMIT", raw_error=exc) from exc
        except APIConnectionError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI connection error (model: %s): %s", self.model, exc)
            raise OpenAIProviderError("OpenAI service unavailable or connection failed.", category="UNAVAILABLE", raw_error=exc) from exc
        except NotFoundError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI model not found: %s", self.model)
            raise OpenAIProviderError(f"OpenAI model '{self.model}' not found or unsupported.", category="INVALID_MODEL", raw_error=exc) from exc
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI generate_reply error: %s (%s)", type(exc).__name__, exc)
            raise OpenAIProviderError(f"OpenAI reply generation error: {type(exc).__name__}", category="UNEXPECTED_ERROR", raw_error=exc) from exc

    def analyze_message(
        self,
        message_text: str,
        context: Optional[dict[str, Any]] = None,
    ) -> AIAnalysisResult:
        """
        Classify intent, sentiment, and language in a single structured prompt.
        Supports English, Bangla, and Banglish (phonetic Bengali).
        """
        client = self._get_client()

        system_instruction = (
            "You are a specialized customer communication classifier for an omnichannel messaging platform. "
            "Analyze the customer's message and return ONLY a valid JSON object with the following fields:\n"
            "- intent: Choose exactly one from [GENERAL_INQUIRY, PRODUCT_INQUIRY, SERVICE_INQUIRY, PRICE_INQUIRY, "
            "ORDER_INQUIRY, BOOKING_INQUIRY, COMPLAINT, REFUND_REQUEST, DELIVERY_INQUIRY, PAYMENT_INQUIRY, "
            "SUPPORT_REQUEST, HUMAN_ASSISTANCE_REQUEST, OTHER]\n"
            "- intent_confidence: A float between 0.0 and 1.0 representing classification confidence.\n"
            "- sentiment: Choose exactly one from [POSITIVE, NEUTRAL, NEGATIVE, URGENT]. Urgent is for immediate escalations, angry churn threats, or critical issues.\n"
            "- language: Detect language code: 'en' for English, 'bn' for Bengali script, 'bn-en' for Banglish (Bengali in Latin script), or appropriate ISO code.\n"
            "Do not include any explanation or markdown formatting, output pure JSON only."
        )

        user_content = f"Customer Message: \"{message_text}\""
        if context and context.get('recent_preview'):
            user_content += f"\nPrevious Context Preview: \"{context.get('recent_preview')}\""

        start_time = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {'role': 'system', 'content': system_instruction},
                    {'role': 'user', 'content': user_content},
                ],
                temperature=0.1,
                max_tokens=150,
                response_format={'type': 'json_object'},
            )
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)

            content = response.choices[0].message.content or '{}'
            data = json.loads(content)
            usage = response.usage

            intent = data.get('intent', 'GENERAL_INQUIRY').upper()
            if intent not in INTENT_CATEGORIES:
                intent = 'OTHER'

            sentiment = data.get('sentiment', 'NEUTRAL').upper()
            if sentiment not in SENTIMENT_CATEGORIES:
                sentiment = 'NEUTRAL'

            language = data.get('language', 'en').lower()
            confidence = float(data.get('intent_confidence', 0.85))

            return AIAnalysisResult(
                intent=intent,
                intent_confidence=confidence,
                sentiment=sentiment,
                language=language,
                prompt_tokens=usage.prompt_tokens if usage else 0,
                completion_tokens=usage.completion_tokens if usage else 0,
                total_tokens=usage.total_tokens if usage else 0,
                latency_ms=elapsed_ms,
                raw_response=data,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning("OpenAI analyze_message failed: %s; falling back to heuristic classification.", exc)
            return self._heuristic_analysis(message_text, elapsed_ms)

    def summarize_conversation(
        self,
        messages: list[dict[str, str]],
        business_context: Optional[str] = None,
    ) -> AISummaryResult:
        """
        Synthesize a structured summary of conversation thread.
        """
        client = self._get_client()

        dialogue = []
        for m in messages:
            sender = m.get('sender', 'Customer')
            text = m.get('text', '')
            dialogue.append(f"{sender}: {text}")
        transcript = "\n".join(dialogue[-25:])

        system_instruction = (
            "You are an expert CRM assistant. Summarize the following customer communication thread into a structured JSON object with these exact keys:\n"
            "- summary: A 2-3 sentence overview of the conversation.\n"
            "- main_question: What is the customer's primary inquiry or problem?\n"
            "- previous_issues: Any past problems mentioned.\n"
            "- commitments_made: Any promises, quotes, or commitments made by the business or assistant.\n"
            "- current_status: Current operational status of the thread (e.g. Awaiting Customer Details, Handled, Escalated).\n"
            "- recommended_action: The clear, concise next step recommended for the human agent.\n"
            "Return valid JSON only."
        )

        prompt = f"Transcript:\n{transcript}"
        if business_context:
            prompt += f"\n\nBusiness Context:\n{business_context}"

        start_time = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {'role': 'system', 'content': system_instruction},
                    {'role': 'user', 'content': prompt},
                ],
                temperature=0.2,
                max_tokens=400,
                response_format={'type': 'json_object'},
            )
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            data = json.loads(response.choices[0].message.content or '{}')
            usage = response.usage

            return AISummaryResult(
                summary=data.get('summary', 'Conversation summary generated.'),
                main_question=data.get('main_question', ''),
                previous_issues=data.get('previous_issues', ''),
                commitments_made=data.get('commitments_made', ''),
                current_status=data.get('current_status', 'Open'),
                recommended_action=data.get('recommended_action', ''),
                prompt_tokens=usage.prompt_tokens if usage else 0,
                completion_tokens=usage.completion_tokens if usage else 0,
                total_tokens=usage.total_tokens if usage else 0,
                latency_ms=elapsed_ms,
            )
        except AuthenticationError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI authentication failed in summarization: %s", exc)
            raise OpenAIProviderError("Invalid or unauthorized OpenAI API key.", category="AUTH_ERROR", raw_error=exc) from exc
        except (APITimeoutError, APIConnectionError) as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI connection/timeout error in summarization: %s", exc)
            raise OpenAIProviderError("OpenAI service unavailable or timed out.", category="UNAVAILABLE", raw_error=exc) from exc
        except RateLimitError as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI rate limit in summarization: %s", exc)
            raise OpenAIProviderError("OpenAI rate limit exceeded during summarization.", category="RATE_LIMIT", raw_error=exc) from exc
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("OpenAI summarize_conversation error: %s (%s)", type(exc).__name__, exc)
            raise OpenAIProviderError(f"OpenAI summarization failed: {type(exc).__name__}", category="UNEXPECTED_ERROR", raw_error=exc) from exc

    @staticmethod
    def _heuristic_analysis(text: str, latency_ms: int = 0) -> AIAnalysisResult:
        """
        Fast, offline fallback classifier when the OpenAI API is unreachable or rate limited.
        Guarantees system continuity without throwing exceptions in webhook worker threads.
        """
        lower = text.lower()

        # Intent heuristic
        intent = 'GENERAL_INQUIRY'
        if any(w in lower for w in ['price', 'cost', 'dam koto', 'koto taka', 'pricing', 'how much']):
            intent = 'PRICE_INQUIRY'
        elif any(w in lower for w in ['product', 'item', 'stock', 'available']):
            intent = 'PRODUCT_INQUIRY'
        elif any(w in lower for w in ['order', 'track', 'shipped', 'delivery', 'courier']):
            intent = 'DELIVERY_INQUIRY'
        elif any(w in lower for w in ['refund', 'return', 'cancel order', 'taka ferot']):
            intent = 'REFUND_REQUEST'
        elif any(w in lower for w in ['human', 'agent', 'operator', 'representative', 'manush', 'kotha bolbo']):
            intent = 'HUMAN_ASSISTANCE_REQUEST'
        elif any(w in lower for w in ['bad', 'terrible', 'worst', 'scam', 'cheat', 'complaint', 'fuchka']):
            intent = 'COMPLAINT'

        # Sentiment heuristic
        sentiment = 'NEUTRAL'
        if any(w in lower for w in ['urgent', 'emergency', 'asap', 'immediately', 'police', 'fraud', 'scam']):
            sentiment = 'URGENT'
        elif any(w in lower for w in ['angry', 'bad', 'worst', 'hate', 'disappointed', 'terrible', 'baje']):
            sentiment = 'NEGATIVE'
        elif any(w in lower for w in ['thank', 'great', 'awesome', 'good', 'love', 'nice', 'dhonnobad', 'bhalo']):
            sentiment = 'POSITIVE'

        # Language heuristic
        language = 'en'
        # Check for Bengali unicode range: \u0980-\u09ff
        if any('\u0980' <= char <= '\u09ff' for char in text):
            language = 'bn'
        elif any(w in lower for w in ['koto', 'taka', 'kemon', 'achhen', 'dhonnobad', 'bhalo', 'shathe', 'bolte']):
            language = 'bn-en'

        return AIAnalysisResult(
            intent=intent,
            intent_confidence=0.70,
            sentiment=sentiment,
            language=language,
            latency_ms=latency_ms,
        )
