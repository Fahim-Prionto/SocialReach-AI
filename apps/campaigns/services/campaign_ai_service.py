"""AI Campaign Assistant grounded in business profile, products, and Knowledge Base."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from django.utils import timezone

from apps.ai_assistant.models import AIUsageLog, BusinessAISettings
from apps.ai_assistant.services.ai_engine import AIEngine
from apps.crm.models import ProductService
from apps.knowledge_base.services.rag_engine import RAGEngine

logger = logging.getLogger(__name__)


class CampaignAIAssistantService:
    """Provides grounded AI copy generation, tone adjustment, and CTA optimization for campaigns."""

    TONES = {
        'PROFESSIONAL': 'Maintain a formal, trustworthy, and articulate B2B tone.',
        'FRIENDLY': 'Warm, conversational, approachable, and encouraging.',
        'PROMOTIONAL': 'High energy, compelling call-to-action, exciting discount/offer focus.',
        'SHORT': 'Concise, punchy, under 160 characters, ideal for quick mobile scanning.',
        'URGENT': 'Creates polite urgency, highlights limited availability or upcoming deadlines.',
        'RETENTION': 'Appreciative of customer loyalty, relationship-oriented, welcoming.',
    }

    @classmethod
    def generate_campaign_draft(
        cls,
        business,
        prompt: str,
        tone: str = 'PROMOTIONAL',
        channel_type: str = 'WHATSAPP',
        include_kb: bool = True,
        user=None,
    ) -> Dict[str, Any]:
        """
        Generates a grounded campaign message draft using business profile,
        products, and Knowledge Base context.
        """
        # 1. Fetch grounded context
        context_parts = []
        context_parts.append(f"Business Name: {business.name}")
        if business.description:
            context_parts.append(f"About Business: {business.description}")

        # Products
        products = ProductService.objects.filter(business=business, status='ACTIVE')[:5]
        if products.exists():
            prod_summary = "; ".join([f"{p.name} (${p.unit_price})" for p in products])
            context_parts.append(f"Key Products/Services: {prod_summary}")

        # Knowledge Base grounding
        if include_kb and prompt:
            try:
                kb_results = RAGEngine.search(business=business, query=prompt, top_k=2)
                if kb_results:
                    kb_text = " ".join([r.get('content', '') for r in kb_results])[:500]
                    context_parts.append(f"Relevant Knowledge Base info: {kb_text}")
            except Exception as exc:
                logger.warning("KB grounding lookup failed: %s", exc)

        grounding_context = "\n".join(context_parts)
        tone_instruction = cls.TONES.get(tone.upper(), cls.TONES['PROMOTIONAL'])

        system_instruction = (
            "You are an expert marketing copywriter for SocialReach AI. "
            "Write a compelling campaign message based on the business context and objective. "
            f"Tone: {tone_instruction} "
            f"Target Channel: {channel_type}. "
            "You may use variables like {{first_name}}, {{customer_name}}, {{business_name}}. "
            "CRITICAL RULES: "
            "1. Do NOT invent fake prices, discounts, refund policies, or guarantees not mentioned in context. "
            "2. Keep the message compliant with messaging guidelines. "
            "3. If details are missing, include bracketed placeholders like [Insert Discount Code]. "
            "4. Human review is required before broadcast."
        )

        full_prompt = (
            f"Business Information:\n{grounding_context}\n\n"
            f"Campaign Goal / User Prompt:\n{prompt}\n\n"
            "Provide:\n"
            "1. Suggested Campaign Title\n"
            "2. Message Content (with {{first_name}})\n"
            "3. Recommended CTA Button Text"
        )

        try:
            provider = AIEngine.get_provider_for_business(business)
            result = provider.complete(
                prompt=full_prompt,
                system_instruction=system_instruction,
                temperature=0.7,
                max_tokens=500,
            )
            raw_text = result.text.strip()

            # Record AI usage log
            AIUsageLog.objects.create(
                business=business,
                user=user,
                tokens_prompt=getattr(result, 'tokens_prompt', 150),
                tokens_completion=getattr(result, 'tokens_completion', 100),
                model_name=getattr(result, 'model_name', 'default-ai'),
                purpose='CAMPAIGN_GENERATION',
            )

            # Parse title, body, and CTA from output
            title, body, cta = cls._parse_ai_output(raw_text)

            return {
                'success': True,
                'title': title,
                'body': body,
                'cta': cta,
                'raw': raw_text,
                'requires_review': True,
            }

        except Exception as exc:
            logger.error("AI campaign generation failed: %s", exc)
            return {
                'success': False,
                'error': str(exc),
                'requires_review': True,
            }

    @classmethod
    def rewrite_message(
        cls,
        business,
        original_message: str,
        action: str = 'IMPROVE',  # IMPROVE, SHORTEN, PROFESSIONAL, PROMOTIONAL, TRANSLATE
        target_language: str = '',
        user=None,
    ) -> Dict[str, Any]:
        """Rewrites or refines an existing message draft according to specified action."""
        if not original_message:
            return {'success': False, 'error': 'Original message cannot be empty.'}

        instructions = {
            'IMPROVE': 'Improve clarity, engagement, and persuasive punch while preserving core intent.',
            'SHORTEN': 'Condense the message to be concise and mobile-friendly under 160 characters.',
            'PROFESSIONAL': 'Rewrite in a formal, respectful, and clear professional B2B tone.',
            'PROMOTIONAL': 'Elevate the excitement, urgency, and promotional appeal with a strong CTA.',
            'TRANSLATE': f'Translate the message accurately into {target_language or "Bengali"}.',
        }
        inst = instructions.get(action.upper(), instructions['IMPROVE'])

        system_instruction = (
            "You are an AI copywriting assistant for SocialReach AI. "
            f"Task: {inst} "
            "Preserve any dynamic variables like {{first_name}} exactly as written."
        )

        try:
            provider = AIEngine.get_provider_for_business(business)
            result = provider.complete(
                prompt=original_message,
                system_instruction=system_instruction,
                temperature=0.5,
                max_tokens=350,
            )
            rewritten = result.text.strip()

            AIUsageLog.objects.create(
                business=business,
                user=user,
                tokens_prompt=getattr(result, 'tokens_prompt', 100),
                tokens_completion=getattr(result, 'tokens_completion', 80),
                model_name=getattr(result, 'model_name', 'default-ai'),
                purpose='CAMPAIGN_REWRITE',
            )

            return {
                'success': True,
                'rewritten_text': rewritten,
                'requires_review': True,
            }
        except Exception as exc:
            logger.error("AI campaign rewrite failed: %s", exc)
            return {'success': False, 'error': str(exc)}

    @classmethod
    def _parse_ai_output(cls, text: str) -> tuple[str, str, str]:
        """Extracts title, body, and CTA from structured LLM response."""
        title = "New Campaign"
        body = text
        cta = "Learn More"

        lines = text.split("\n")
        body_lines = []
        for line in lines:
            line_str = line.strip()
            if line_str.lower().startswith(('1. suggested campaign title:', 'title:')):
                title = line_str.split(':', 1)[1].strip().strip('"')
            elif line_str.lower().startswith(('3. recommended cta button text:', 'cta:')):
                cta = line_str.split(':', 1)[1].strip().strip('"')
            elif line_str.lower().startswith(('2. message content:', 'message:')):
                continue
            else:
                body_lines.append(line)

        if body_lines:
            body = "\n".join(body_lines).strip()

        return title, body, cta
