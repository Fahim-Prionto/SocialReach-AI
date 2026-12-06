"""
Platform AI Pool Router with Automatic Token-Limit & Health Failover.
Allows Super Admin to configure multiple AI API keys & models in the database
(without .env) and automatically switches to the next healthy model/key if one
hits its token limit or goes down.
"""
from __future__ import annotations

import logging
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
                max_tokens=5,
            )
            FailoverPlatformAIProvider._record_success(entry, getattr(res, 'total_tokens', 0))
            return True, f"Healthy ({entry.model_name}, {res.latency_ms}ms)"
        except Exception as exc:
            FailoverPlatformAIProvider._record_failure(entry, exc)
            return False, str(exc)
