"""
Central AI Intelligence Engine for SocialReach AI.
Orchestrates message comprehension (intent, sentiment, language), intelligent
reply generation, response validation, human handover, and telemetry logging.
"""
from __future__ import annotations

import logging
from typing import Optional

from django.db import transaction
from django.utils import timezone

from apps.ai_assistant.models import (
    AIConversationState,
    AIMessageAnalysis,
    AIUsageLog,
    BusinessAISettings,
)
from apps.ai_assistant.providers.base import (
    AIAnalysisResult,
    AICompletionResult,
    AISummaryResult,
    BaseAIProvider,
)
from apps.ai_assistant.providers.openai_provider import OpenAIProvider
from apps.ai_assistant.services.handover_service import AIHandoverService
from apps.ai_assistant.services.prompt_builder import AIPromptBuilder
from apps.ai_assistant.services.response_validator import AIResponseValidator
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)


class AIEngine:
    """Central engine orchestrating AI processing across all communication channels."""

    @classmethod
    def get_provider_for_business(cls, ai_settings: Any) -> BaseAIProvider:
        """
        Returns the configured AI provider for this business:
        1. Business custom encrypted API key (if configured), else
        2. Super Admin PlatformAIProvider pool with automatic failover (if active entries exist), else
        3. System .env OPENAI_API_KEY fallback.
        """
        if not hasattr(ai_settings, 'get_api_key'):
            ai_settings = BusinessAISettings.get_for_business(ai_settings)

        if getattr(ai_settings, 'api_key_encrypted', ''):
            custom_key = ai_settings.get_api_key()
            if custom_key:
                return OpenAIProvider(
                    api_key=custom_key,
                    model=ai_settings.model_name or 'gpt-4o-mini',
                )

        from apps.superadmin.models import PlatformAIProvider
        from apps.ai_assistant.providers.platform_router import FailoverPlatformAIProvider
        if PlatformAIProvider.objects.filter(is_active=True).exists():
            return FailoverPlatformAIProvider(preferred_model=ai_settings.model_name)

        return OpenAIProvider(
            api_key=ai_settings.get_api_key(),
            model=ai_settings.model_name or 'gpt-4o-mini',
        )

    @classmethod
    @transaction.atomic
    def process_inbound_message(cls, message: Message) -> Optional[AIMessageAnalysis]:
        """
        Primary entrypoint invoked when a customer message is received from any channel.
        Executes:
        1. Tenant AI configuration lookup and idempotency check.
        2. Intent, sentiment, and language classification.
        3. Human handover trigger evaluation.
        4. Reply generation (suggestion / autonomous reply).
        5. Safe response validation.
        6. Outbound auto-dispatch if enabled, compliant, and not duplicate.
        """
        # Only process inbound messages from customers
        if message.direction != Message.Direction.INBOUND or not message.text_content:
            return None

        business = message.business
        conversation = message.conversation

        # Idempotency guard: prevent duplicate AI processing on retries or concurrent hooks
        existing_analysis = AIMessageAnalysis.objects.filter(message=message).first()
        if existing_analysis:
            logger.info("Message #%d already processed by AI — returning existing analysis.", message.pk)
            return existing_analysis

        ai_settings = BusinessAISettings.get_for_business(business)
        if not ai_settings.is_enabled:
            return None

        # Lock conversation state to prevent race conditions across concurrent workers
        ai_state, _ = AIConversationState.objects.select_for_update().get_or_create(
            conversation=conversation,
            defaults={'business': business},
        )

        provider = cls.get_provider_for_business(ai_settings)

        # ── 1. Classification (Intent, Sentiment, Language) ──────────────────
        try:
            analysis_res = provider.analyze_message(
                message_text=message.text_content,
                context={'recent_preview': conversation.last_message_preview},
            )
            classification_success = True
            classification_error = ""
        except Exception as exc:
            logger.error("AI analysis failed for msg #%d: %s", message.pk, exc)
            analysis_res = AIAnalysisResult()
            classification_success = False
            classification_error = str(exc)[:500]

        # Update conversation state with detected attributes
        ai_state.detected_intent = analysis_res.intent
        ai_state.detected_sentiment = analysis_res.sentiment
        ai_state.detected_language = analysis_res.language
        ai_state.last_intent_confidence = analysis_res.intent_confidence
        ai_state.save(update_fields=[
            'detected_intent', 'detected_sentiment', 'detected_language',
            'last_intent_confidence', 'updated_at',
        ])

        # Log classification telemetry
        cls._log_usage(
            business=business,
            conversation=conversation,
            action_type=AIUsageLog.ActionType.CLASSIFICATION,
            model=getattr(provider, 'model', 'gpt-4o-mini'),
            tokens=analysis_res.total_tokens,
            prompt_tokens=analysis_res.prompt_tokens,
            completion_tokens=analysis_res.completion_tokens,
            latency_ms=analysis_res.latency_ms,
            success=classification_success,
            error_msg=classification_error,
        )

        # ── 2. Evaluate Handover Triggers ─────────────────────────────────────
        requires_handover, handover_reason = AIHandoverService.evaluate_handover_need(
            conversation=conversation,
            message_text=message.text_content,
            detected_intent=analysis_res.intent,
            detected_sentiment=analysis_res.sentiment,
            intent_confidence=analysis_res.intent_confidence,
            ai_settings=ai_settings,
        )

        if requires_handover and handover_reason:
            AIHandoverService.execute_handover(conversation, handover_reason, ai_state)
            # Create analysis record
            analysis = AIMessageAnalysis.objects.create(
                message=message,
                conversation=conversation,
                business=business,
                detected_intent=analysis_res.intent,
                intent_confidence=analysis_res.intent_confidence,
                detected_sentiment=analysis_res.sentiment,
                detected_language=analysis_res.language,
                requires_handover=True,
                handover_trigger=handover_reason,
            )
            return analysis

        # ── 3. Generate Reply Suggestion / Auto-Reply ─────────────────────────
        reply_res: Optional[AICompletionResult] = None
        validated_text = ""
        is_valid_reply = False
        validation_reason = None
        generation_failed = False

        if ai_settings.suggestions_enabled or ai_settings.auto_reply_enabled:
            try:
                reply_res = cls._generate_reply_for_conversation(
                    conversation=conversation,
                    user_message=message.text_content,
                    ai_settings=ai_settings,
                    provider=provider,
                    detected_language=analysis_res.language,
                )
            except Exception as exc:
                logger.warning("AI reply generation failed for msg #%d: %s", message.pk, exc)
                generation_failed = True
                cls._log_usage(
                    business=business,
                    conversation=conversation,
                    action_type=AIUsageLog.ActionType.SUGGESTION if not ai_settings.auto_reply_enabled else AIUsageLog.ActionType.AUTO_REPLY,
                    model=getattr(provider, 'model', 'gpt-4o-mini'),
                    tokens=0,
                    success=False,
                    error_msg=str(exc)[:500],
                )
                reply_res = None

            if reply_res:
                validation_result = AIResponseValidator.validate_reply(
                    reply_text=reply_res.content,
                    confidence_score=reply_res.confidence_score,
                    ai_settings=ai_settings,
                )
                is_valid_reply = validation_result.is_valid
                validated_text = validation_result.validated_text
                validation_reason = validation_result.failure_reason

                ai_state.last_suggestion = validated_text
                ai_state.last_suggestion_confidence = reply_res.confidence_score
                ai_state.save(update_fields=['last_suggestion', 'last_suggestion_confidence', 'updated_at'])

                cls._log_usage(
                    business=business,
                    conversation=conversation,
                    action_type=AIUsageLog.ActionType.SUGGESTION,
                    model=getattr(provider, 'model', 'gpt-4o-mini'),
                    tokens=reply_res.total_tokens,
                    prompt_tokens=reply_res.prompt_tokens,
                    completion_tokens=reply_res.completion_tokens,
                    latency_ms=reply_res.latency_ms,
                    success=True,
                )
            elif generation_failed:
                # Provider failure: fallback response saved as suggestion for human agent; auto-send suppressed
                validated_text = ai_settings.fallback_response
                is_valid_reply = False
                validation_reason = "PROVIDER_FAILURE"
                ai_state.last_suggestion = validated_text
                ai_state.last_suggestion_confidence = 0.0
                ai_state.save(update_fields=['last_suggestion', 'last_suggestion_confidence', 'updated_at'])

        # ── 4. Dispatch Auto-Reply if Configured, Permitted & Non-Duplicate ──
        auto_replied = False
        can_auto_reply = (
            ai_settings.auto_reply_enabled
            and ai_state.mode == AIConversationState.ControlMode.AI_ACTIVE
            and is_valid_reply
            and bool(validated_text)
            and not generation_failed
        )

        # Concurrency & duplicate outbound prevention: check if an outbound message has already been sent
        if can_auto_reply:
            already_dispatched = Message.objects.filter(
                conversation=conversation,
                direction=Message.Direction.OUTBOUND,
                created_at__gte=message.created_at,
            ).exists()
            if already_dispatched:
                logger.info(
                    "Outbound reply already exists for conv #%d since msg #%d — skipping duplicate auto-reply.",
                    conversation.pk, message.pk,
                )
                can_auto_reply = False

        if can_auto_reply:
            auto_replied = cls._dispatch_auto_reply(
                conversation=conversation,
                reply_text=validated_text,
                business=business,
            )
            if auto_replied and reply_res:
                cls._log_usage(
                    business=business,
                    conversation=conversation,
                    action_type=AIUsageLog.ActionType.AUTO_REPLY,
                    model=getattr(provider, 'model', 'gpt-4o-mini'),
                    tokens=reply_res.total_tokens,
                    prompt_tokens=reply_res.prompt_tokens,
                    completion_tokens=reply_res.completion_tokens,
                    latency_ms=reply_res.latency_ms,
                    success=True,
                )
        elif ai_settings.auto_reply_enabled and ai_state.mode == AIConversationState.ControlMode.AI_ACTIVE and not generation_failed and validation_reason:
            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.AUTO_REPLY,
                model=getattr(provider, 'model', 'gpt-4o-mini'),
                tokens=0,
                success=False,
                error_msg=f"Auto-reply suppressed: {validation_reason}",
            )

        # ── 5. Record Message Analysis Record ────────────────────────────────
        analysis = AIMessageAnalysis.objects.create(
            message=message,
            conversation=conversation,
            business=business,
            detected_intent=analysis_res.intent,
            intent_confidence=analysis_res.intent_confidence,
            detected_sentiment=analysis_res.sentiment,
            detected_language=analysis_res.language,
            suggested_reply=validated_text if is_valid_reply else (reply_res.content if reply_res else validated_text),
            reply_confidence=reply_res.confidence_score if reply_res else 0.0,
            requires_handover=False,
            auto_replied=auto_replied,
        )
        return analysis

    @classmethod
    def generate_suggestion(cls, conversation: Conversation) -> AICompletionResult:
        """
        Generates a fresh suggested response for human agent view in Unified Inbox.
        Catches provider errors and provides fallback without unhandled exceptions.
        """
        business = conversation.business
        ai_settings = BusinessAISettings.get_for_business(business)
        provider = cls.get_provider_for_business(ai_settings)

        # Fetch last customer message
        last_inbound = Message.objects.filter(
            conversation=conversation,
            direction=Message.Direction.INBOUND,
        ).order_by('-created_at').first()

        last_text = last_inbound.text_content if last_inbound else conversation.last_message_preview or 'Hello'

        ai_state, _ = AIConversationState.objects.get_or_create(
            conversation=conversation,
            defaults={'business': business},
        )

        try:
            reply_res = cls._generate_reply_for_conversation(
                conversation=conversation,
                user_message=last_text,
                ai_settings=ai_settings,
                provider=provider,
                detected_language=ai_state.detected_language,
            )
            validation_result = AIResponseValidator.validate_reply(
                reply_text=reply_res.content,
                confidence_score=reply_res.confidence_score,
                ai_settings=ai_settings,
            )
            validated_text = validation_result.validated_text

            ai_state.last_suggestion = validated_text
            ai_state.last_suggestion_confidence = reply_res.confidence_score
            ai_state.save(update_fields=['last_suggestion', 'last_suggestion_confidence', 'updated_at'])

            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.SUGGESTION,
                model=getattr(provider, 'model', 'gpt-4o-mini'),
                tokens=reply_res.total_tokens,
                prompt_tokens=reply_res.prompt_tokens,
                completion_tokens=reply_res.completion_tokens,
                latency_ms=reply_res.latency_ms,
                success=True,
            )

            return AICompletionResult(
                content=validated_text,
                confidence_score=reply_res.confidence_score,
                prompt_tokens=reply_res.prompt_tokens,
                completion_tokens=reply_res.completion_tokens,
                total_tokens=reply_res.total_tokens,
                model=reply_res.model,
                latency_ms=reply_res.latency_ms,
            )
        except Exception as exc:
            logger.warning("Error generating AI suggestion for conv #%d: %s", conversation.pk, exc)
            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.SUGGESTION,
                model=getattr(provider, 'model', 'gpt-4o-mini'),
                tokens=0,
                success=False,
                error_msg=str(exc)[:500],
            )
            fallback_text = ai_settings.fallback_response or "Our team is here to assist you."
            ai_state.last_suggestion = fallback_text
            ai_state.last_suggestion_confidence = 0.0
            ai_state.save(update_fields=['last_suggestion', 'last_suggestion_confidence', 'updated_at'])

            return AICompletionResult(
                content=fallback_text,
                confidence_score=0.0,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                model=getattr(provider, 'model', 'fallback'),
                latency_ms=0,
            )

    @classmethod
    def generate_summary(cls, conversation: Conversation) -> AISummaryResult:
        """
        Synthesizes a structured conversation summary and stores it on AIConversationState.
        Catches provider errors gracefully and logs telemetry.
        """
        business = conversation.business
        ai_settings = BusinessAISettings.get_for_business(business)
        provider = cls.get_provider_for_business(ai_settings)

        # Retrieve recent messages in chronological order
        recent_messages = list(
            Message.objects.filter(conversation=conversation)
            .order_by('created_at')[:30]
        )

        formatted_messages = []
        for m in recent_messages:
            sender = "Customer" if m.direction == Message.Direction.INBOUND else "Agent"
            formatted_messages.append({'sender': sender, 'text': m.text_content})

        try:
            summary_res = provider.summarize_conversation(
                messages=formatted_messages,
                business_context=ai_settings.business_instructions,
            )

            # Update conversation AI state
            ai_state, _ = AIConversationState.objects.get_or_create(
                conversation=conversation,
                defaults={'business': business},
            )
            ai_state.conversation_summary = summary_res.summary
            ai_state.summary_updated_at = timezone.now()
            ai_state.metadata['summary_details'] = {
                'main_question': summary_res.main_question,
                'previous_issues': summary_res.previous_issues,
                'commitments_made': summary_res.commitments_made,
                'current_status': summary_res.current_status,
                'recommended_action': summary_res.recommended_action,
            }
            ai_state.save(update_fields=['conversation_summary', 'summary_updated_at', 'metadata', 'updated_at'])

            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.SUMMARY,
                model=getattr(provider, 'model', 'gpt-4o-mini'),
                tokens=summary_res.total_tokens,
                prompt_tokens=summary_res.prompt_tokens,
                completion_tokens=summary_res.completion_tokens,
                latency_ms=summary_res.latency_ms,
                success=True,
            )

            return summary_res
        except Exception as exc:
            logger.warning("Error summarizing conversation #%d: %s", conversation.pk, exc)
            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.SUMMARY,
                model=getattr(provider, 'model', 'gpt-4o-mini'),
                tokens=0,
                success=False,
                error_msg=str(exc)[:500],
            )
            fallback_summary = AISummaryResult(
                summary="Conversation summary is currently unavailable due to AI service disruption.",
                main_question="N/A",
                current_status=conversation.get_status_display() if hasattr(conversation, 'get_status_display') else "Open",
                recommended_action="Review recent messages manually in Unified Inbox.",
            )
            return fallback_summary

    @classmethod
    def _generate_reply_for_conversation(
        cls,
        conversation: Conversation,
        user_message: str,
        ai_settings: BusinessAISettings,
        provider: BaseAIProvider,
        detected_language: Optional[str] = None,
        rag_context: Optional[str] = None,
    ) -> AICompletionResult:
        """Helper to build prompt, retrieve thread history, and call LLM."""
        if rag_context is None:
            try:
                from apps.knowledge_base.services.rag_engine import RAGEngine
                rag_res = RAGEngine.retrieve_context(
                    business=conversation.business,
                    query_text=user_message,
                )
                if rag_res.has_knowledge:
                    rag_context = rag_res.context
            except Exception as rag_exc:
                logger.debug("RAG context retrieval in _generate_reply_for_conversation skipped: %s", rag_exc)

        system_prompt = AIPromptBuilder.build_system_prompt(
            ai_settings=ai_settings,
            customer_language=detected_language,
            rag_context=rag_context,
        )

        # Fetch last 6 messages for context
        recent = list(
            Message.objects.filter(conversation=conversation)
            .order_by('-created_at')[:6]
        )
        recent.reverse()

        history = []
        for m in recent:
            if m.text_content == user_message:
                continue
            role = 'assistant' if m.direction == Message.Direction.OUTBOUND else 'user'
            history.append({'role': role, 'content': m.text_content})

        return provider.generate_reply(
            system_prompt=system_prompt,
            conversation_history=history,
            user_message=user_message,
            max_tokens=800,
        )

    @classmethod
    def _dispatch_auto_reply(
        cls,
        conversation: Conversation,
        reply_text: str,
        business,
    ) -> bool:
        """
        Dispatches an automated outbound reply using the existing channel service.
        Respects active channel connections, token encryption, and 24h messaging windows.
        """
        conn = conversation.channel_connection
        if not conn or conn.status != ChannelConnection.Status.CONNECTED:
            logger.info("Cannot auto-reply: channel connection not connected.")
            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.AUTO_REPLY,
                model='channel-dispatch',
                tokens=0,
                success=False,
                error_msg="Cannot auto-reply: channel connection is not connected.",
            )
            return False

        try:
            # WhatsApp Channel
            if conversation.channel_type == ChannelConnection.ChannelType.WHATSAPP:
                from apps.whatsapp.services.message_service import WhatsAppMessageService
                WhatsAppMessageService.send_text_message(
                    conversation=conversation,
                    text=reply_text,
                    sender_user=None,  # System AI sender
                )
                logger.info("Dispatched automated WhatsApp reply for conv #%d.", conversation.pk)
                return True

            # Facebook Messenger Channel
            elif conversation.channel_type == ChannelConnection.ChannelType.FACEBOOK:
                from apps.integrations.services.messenger_service import MessengerService
                MessengerService.send_text_message(
                    conversation=conversation,
                    text=reply_text,
                    sender_user=None,
                )
                logger.info("Dispatched automated Messenger reply for conv #%d.", conversation.pk)
                return True

            # Instagram Direct Channel
            elif conversation.channel_type == ChannelConnection.ChannelType.INSTAGRAM:
                from apps.integrations.services.instagram_service import InstagramService
                InstagramService.send_text_message(
                    conversation=conversation,
                    text=reply_text,
                    sender_user=None,
                )
                logger.info("Dispatched automated Instagram reply for conv #%d.", conversation.pk)
                return True

        except Exception as exc:
            logger.warning("Auto-reply dispatch skipped / failed for conv #%d: %s", conversation.pk, exc)
            cls._log_usage(
                business=business,
                conversation=conversation,
                action_type=AIUsageLog.ActionType.AUTO_REPLY,
                model='channel-dispatch',
                tokens=0,
                success=False,
                error_msg=f"Auto-reply send failed: {str(exc)[:450]}",
            )
            return False

        return False

    @staticmethod
    def _log_usage(
        business,
        conversation,
        action_type: str,
        model: str,
        tokens: int,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        success: bool = True,
        error_msg: str = '',
    ) -> None:
        """Persists token consumption, latency, and estimated cost metrics."""
        try:
            from apps.ai_assistant.services.cost_calculator import calculate_estimated_cost
            cost = calculate_estimated_cost(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            AIUsageLog.objects.create(
                business=business,
                conversation=conversation,
                action_type=action_type,
                provider='OPENAI',
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                success=success,
                error_message=error_msg,
            )
        except Exception as exc:
            logger.warning("Failed to save AIUsageLog: %s", exc)
