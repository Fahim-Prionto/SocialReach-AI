"""
Platform AI Pool Router with Automatic Token-Limit & Health Failover.
Allows Super Admin to configure multiple AI API keys & models in the database
(without .env) and automatically switches to the next healthy model/key if one
hits its token limit or goes down.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from django.db.models import F, Q
from django.utils import timezone

from apps.ai_assistant.providers.base import (
    AIAnalysisResult,
    AICompletionResult,
    AISummaryResult,
    BaseAIProvider,
)
from apps.ai_assistant.providers.openai_provider import OpenAIProvider, OpenAIProviderError

logger = logging.getLogger(__name__)

DEFAULT_BASE_URLS = {
    'OPENAI': '',
    'GEMINI_COMPAT': 'https://generativelanguage.googleapis.com/v1beta/openai/',
    'GROQ': 'https://api.groq.com/openai/v1',
    'OPENROUTER': 'https://openrouter.ai/api/v1',
    'CUSTOM': '',
}

DEFAULT_MODELS = {
    'OPENAI': 'gpt-4o-mini',
    'GEMINI_COMPAT': 'gemini-2.5-flash',
    'GROQ': 'llama-3.3-70b-versatile',
    'OPENROUTER': 'openai/gpt-4o-mini',
    'CUSTOM': 'gpt-4o-mini',
}

PROVIDER_LABELS = {
    'OPENAI': 'OpenAI',
    'GEMINI_COMPAT': 'Google Gemini',
    'GROQ': 'Groq',
    'OPENROUTER': 'OpenRouter',
    'CUSTOM': 'Custom AI',
}

FALLBACK_MODELS_BY_PROVIDER = {
    'OPENAI': ['gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4o', 'gpt-3.5-turbo'],
    'GEMINI_COMPAT': ['gemini-2.5-flash', 'gemini-2.0-flash', 'gemini-2.5-flash-lite', 'gemini-1.5-flash'],
    'GROQ': ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant', 'gemma2-9b-it'],
    'OPENROUTER': ['openai/gpt-4o-mini', 'google/gemini-2.0-flash-001', 'meta-llama/llama-3.3-70b-instruct:free'],
}


def detect_provider_from_key(raw_key: str) -> dict[str, str]:
    """
    Infer provider type, default model, OpenAI-compatible base URL, and display
    label from an API key prefix so Super Admin only has to paste a key.
    """
    key = (raw_key or '').strip()
    specs = [
        ('AIza', 'GEMINI_COMPAT', 'gemini-2.5-flash', DEFAULT_BASE_URLS['GEMINI_COMPAT'], 'Google Gemini'),
        ('gsk_', 'GROQ', 'llama-3.3-70b-versatile', DEFAULT_BASE_URLS['GROQ'], 'Groq'),
        ('sk-or-', 'OPENROUTER', 'openai/gpt-4o-mini', DEFAULT_BASE_URLS['OPENROUTER'], 'OpenRouter'),
        ('xai-', 'CUSTOM', 'grok-3-mini', 'https://api.x.ai/v1', 'xAI Grok'),
        ('sk-ant-', 'CUSTOM', 'claude-3-5-haiku-latest', 'https://api.anthropic.com/v1/', 'Anthropic Claude'),
        ('csk-', 'CUSTOM', 'llama-3.3-70b', 'https://api.cerebras.ai/v1', 'Cerebras'),
        ('hf_', 'CUSTOM', 'meta-llama/Llama-3.1-8B-Instruct', 'https://router.huggingface.co/v1', 'HuggingFace'),
        ('nvapi-', 'CUSTOM', 'meta/llama-3.1-70b-instruct', 'https://integrate.api.nvidia.com/v1', 'NVIDIA NIM'),
        ('sk-', 'OPENAI', 'gpt-4o-mini', '', 'OpenAI'),
    ]
    for prefix, provider, model_name, base_url, label in specs:
        if key.startswith(prefix):
            return {
                'provider': provider,
                'model_name': model_name,
                'base_url': base_url,
                'label': label,
            }
    return {
        'provider': 'OPENAI',
        'model_name': 'gpt-4o-mini',
        'base_url': '',
        'label': 'AI Provider',
    }


class FailoverPlatformAIProvider(BaseAIProvider):
    """Routes AI calls through Super Admin's active PlatformAIProvider pool with automatic failover."""

    def __init__(self, preferred_model: Optional[str] = None) -> None:
        self.preferred_model = (preferred_model or '').strip()
        self.model = self.preferred_model or 'gpt-4o-mini'

    @staticmethod
    def _candidate_entries():
        from apps.superadmin.models import PlatformAIProvider

        return list(
            PlatformAIProvider.objects.filter(is_active=True)
            .exclude(health_status__in=[
                PlatformAIProvider.HealthStatus.DOWN,
                PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED,
            ])
            .filter(Q(token_limit__isnull=True) | Q(tokens_used__lt=F('token_limit')))
            .order_by('priority', 'id')
        )

    @staticmethod
    def _build_provider(entry) -> OpenAIProvider:
        base_url = entry.base_url or DEFAULT_BASE_URLS.get(entry.provider, '') or None
        return OpenAIProvider(
            api_key=entry.get_api_key(),
            model=entry.model_name or 'gpt-4o-mini',
            base_url=base_url,
            max_retries=1,
        )

    @staticmethod
    def _record_success(entry, total_tokens: int) -> None:
        from apps.superadmin.models import PlatformAIProvider

        PlatformAIProvider.objects.filter(pk=entry.pk).update(
            tokens_used=F('tokens_used') + max(0, int(total_tokens or 0)),
            consecutive_failures=0,
            health_status=PlatformAIProvider.HealthStatus.HEALTHY,
            last_error='',
            last_health_check_at=timezone.now(),
        )
        entry.refresh_from_db(fields=['tokens_used', 'token_limit'])
        if entry.token_limit is not None and entry.tokens_used >= entry.token_limit:
            PlatformAIProvider.objects.filter(pk=entry.pk).update(
                health_status=PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED,
                last_error='Configured token limit reached.',
            )

    @staticmethod
    def _record_failure(entry, exc: Exception) -> None:
        from apps.superadmin.models import PlatformAIProvider

        cat = getattr(exc, 'category', '')
        msg = str(exc)[:500]
        if cat == 'RATE_LIMIT' or 'quota' in msg.lower() or 'insufficient_quota' in msg.lower():
            new_status = PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED
        else:
            new_status = PlatformAIProvider.HealthStatus.DOWN

        PlatformAIProvider.objects.filter(pk=entry.pk).update(
            health_status=new_status,
            last_error=msg,
            consecutive_failures=F('consecutive_failures') + 1,
            last_health_check_at=timezone.now(),
        )
        logger.warning(
            "PlatformAIProvider #%s (%s/%s) marked %s (%s); failing over to next model.",
            entry.id, entry.provider, entry.model_name, new_status, msg,
        )

    def _execute_with_failover(self, method_name: str, *args, **kwargs):
        candidates = self._candidate_entries()
        if not candidates:
            raise OpenAIProviderError(
                "No healthy Platform AI providers with remaining token quota are available.",
                category="AUTH_ERROR",
            )

        last_exc: Optional[Exception] = None
        for entry in candidates:
            provider = self._build_provider(entry)
            try:
                fn = getattr(provider, method_name)
                res = fn(*args, **kwargs)
                self._record_success(entry, getattr(res, 'total_tokens', 0))
                self.model = entry.model_name
                return res
            except Exception as exc:
                last_exc = exc
                self._record_failure(entry, exc)
                continue

        if isinstance(last_exc, OpenAIProviderError):
            raise last_exc
        raise OpenAIProviderError(str(last_exc or "All platform AI providers failed."), category="PROVIDER_ERROR", raw_error=last_exc)

    def generate_reply(
        self,
        system_prompt: str,
        conversation_history: list[dict[str, str]],
        user_message: str,
        temperature: float = 0.4,
        max_tokens: int = 350,
    ) -> AICompletionResult:
        return self._execute_with_failover(
            'generate_reply',
            system_prompt,
            conversation_history,
            user_message,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def analyze_message(
        self,
        message_text: str,
        context: Optional[dict[str, Any]] = None,
    ) -> AIAnalysisResult:
        return self._execute_with_failover('analyze_message', message_text, context=context)

    def summarize_conversation(
        self,
        messages: list[dict[str, str]],
        business_context: Optional[str] = None,
    ) -> AISummaryResult:
        return self._execute_with_failover('summarize_conversation', messages, business_context=business_context)

    def complete(self, **kwargs) -> AICompletionResult:
        return self._execute_with_failover('complete', **kwargs)


class PlatformAIHealthService:
    """Runs live health checks on Super Admin-configured AI provider entries."""

    @classmethod
    def check_provider_health(cls, entry) -> tuple[bool, str]:
        from apps.superadmin.models import PlatformAIProvider

        now = timezone.now()
        if not entry.has_quota_remaining:
            entry.health_status = PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED
            entry.last_error = 'Configured token limit reached.'
            entry.last_health_check_at = now
            entry.save(update_fields=['health_status', 'last_error', 'last_health_check_at'])
            return False, 'Token limit reached.'

        try:
            provider = FailoverPlatformAIProvider._build_provider(entry)
            res = provider.generate_reply(
                system_prompt='Health check. Reply with OK.',
                conversation_history=[],
                user_message='ping',
                temperature=0.0,
                max_tokens=20,
            )
            FailoverPlatformAIProvider._record_success(entry, getattr(res, 'total_tokens', 0))
            return True, f"Healthy ({entry.model_name}, {res.latency_ms}ms)"
        except Exception as exc:
            FailoverPlatformAIProvider._record_failure(entry, exc)
            return False, str(exc)

    @classmethod
    def _discover_first_chat_model(cls, entry) -> Optional[str]:
        """Query /models on an OpenAI-compatible endpoint to pick an available model."""
        try:
            provider = FailoverPlatformAIProvider._build_provider(entry)
            client = provider._get_client()
            page = client.models.list()
            for item in getattr(page, 'data', []) or []:
                mid = (getattr(item, 'id', '') or '').strip()
                if not mid:
                    continue
                low = mid.lower()
                if any(skip in low for skip in ('embed', 'whisper', 'tts', 'dall-e', 'moderation', 'audio', 'realtime', 'imagen', 'veo')):
                    continue
                return mid.removeprefix('models/')
        except Exception:
            return None
        return None

    @classmethod
    def check_and_autofix_provider(cls, entry) -> tuple[bool, str]:
        """
        Verify a newly added provider entry and automatically resolve common
        model/endpoint mismatches (e.g. DeepSeek 32-hex sk- keys or fallback models).
        """
        ok, msg = cls.check_provider_health(entry)
        if ok:
            return True, msg

        raw_key = entry.get_api_key()
        entry.refresh_from_db()

        # DeepSeek keys share OpenAI's 'sk-' prefix (32 lowercase hex chars after 'sk-').
        if entry.provider == 'OPENAI' and not entry.base_url and re.fullmatch(r'sk-[0-9a-fA-F]{32}', raw_key):
            entry.provider = 'CUSTOM'
            entry.base_url = 'https://api.deepseek.com/v1'
            entry.model_name = 'deepseek-chat'
            if entry.name.startswith('OpenAI'):
                entry.name = f"DeepSeek ({raw_key[-4:]})"
            entry.save(update_fields=['provider', 'base_url', 'model_name', 'name', 'updated_at'])
            ok, msg = cls.check_provider_health(entry)
            if ok:
                return True, msg

        # Try known fallback models or live /models discovery if the model ID was rejected.
        lower_msg = msg.lower()
        if any(hint in lower_msg for hint in ('invalid_model', 'invalid_request', 'not found', 'does not exist', 'unsupported')):
            candidates = list(FALLBACK_MODELS_BY_PROVIDER.get(entry.provider, []))
            discovered = cls._discover_first_chat_model(entry)
            if discovered and discovered not in candidates:
                candidates.insert(0, discovered)
            for candidate in candidates:
                if candidate == entry.model_name:
                    continue
                entry.model_name = candidate
                entry.save(update_fields=['model_name', 'updated_at'])
                ok, msg = cls.check_provider_health(entry)
                if ok:
                    return True, msg

        return False, msg
