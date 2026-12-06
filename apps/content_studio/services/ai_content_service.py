"""
AI Content Studio Assistant grounded in Business profile, active CRM ProductService catalog,
and Business Knowledge Base (RAGEngine). All generated outputs carry `requires_human_review=True`.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from apps.ai_assistant.models import AIUsageLog
from apps.ai_assistant.services.ai_engine import AIEngine
from apps.crm.models import ProductService
from apps.knowledge_base.services.rag_engine import RAGEngine

logger = logging.getLogger(__name__)


class AIContentStudioService:
    """Provides grounded AI caption drafting, rewrites, hooks/CTAs, and hashtag generation."""

    TONE_GUIDANCE = {
        'PROFESSIONAL': 'Formal, credible, clear, B2B-appropriate voice.',
        'FRIENDLY': 'Warm, approachable, conversational, community-oriented voice.',
        'PROMOTIONAL': 'Exciting, value-driven, clear call to action without fabricated discounts.',
        'EDUCATIONAL': 'Informative, structured, helpful, tip-focused social post.',
        'STORYTELLING': 'Engaging narrative opening with emotional hook and clear takeaway.',
        'SHORT': 'Ultra-concise, punchy, scroll-stopping micro-copy.',
    }

    @classmethod
    def _gather_grounding_context(cls, business, topic: str, include_kb: bool = True) -> str:
        parts = [f"Business Name: {business.name}"]
        if getattr(business, 'description', ''):
            parts.append(f"About Business: {business.description}")

        try:
            products = ProductService.objects.filter(business=business, status='ACTIVE')[:5]
            if products:
                prod_list = "; ".join(f"{p.name} ({p.unit_price})" for p in products)
                parts.append(f"Catalog Products/Services: {prod_list}")
        except Exception as exc:
            logger.debug("Product catalog grounding skipped: %s", exc)

        if include_kb and topic:
            try:
                rag_res = RAGEngine.retrieve_context(business=business, query_text=topic, top_k=2, log_search=False)
                if rag_res and rag_res.has_knowledge:
                    snippet = rag_res.context[:600]
                    if snippet:
                        parts.append(f"Knowledge Base Facts: {snippet}")
            except Exception as exc:
                logger.warning("KB grounding lookup failed: %s", exc)

        return "\n".join(parts)

    @staticmethod
    def _record_usage(business, res) -> None:
        p_tok = int(getattr(res, 'tokens_prompt', getattr(res, 'prompt_tokens', 100)) or 0)
        c_tok = int(getattr(res, 'tokens_completion', getattr(res, 'completion_tokens', 100)) or 0)
        AIUsageLog.objects.create(
            business=business,
            action_type=AIUsageLog.ActionType.SUGGESTION,
            model=str(getattr(res, 'model_name', getattr(res, 'model', 'gpt-4o-mini')) or 'gpt-4o-mini')[:100],
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=p_tok + c_tok,
        )

    @staticmethod
    def _extract_hashtags(text: str, limit: int = 20) -> list[str]:
        found = re.findall(r'#([A-Za-z0-9_]+)', text or '')
        cleaned: list[str] = []
        seen = set()
        for raw in found:
            tag = raw.strip()
            low = tag.lower()
            if tag and low not in seen:
                seen.add(low)
                cleaned.append(tag)
            if len(cleaned) >= limit:
                break
        return cleaned

    @classmethod
    def generate_caption(
        cls,
        *,
        business,
        prompt: str,
        platform: str = 'BOTH',
        tone: str = 'FRIENDLY',
        language: str = 'English',
        include_kb: bool = True,
        user=None,
    ) -> dict[str, Any]:
        if not (prompt or '').strip():
            return {'success': False, 'error': 'Please describe the topic or goal of the post.', 'requires_human_review': True}

        grounding = cls._gather_grounding_context(business, prompt, include_kb=include_kb)
        tone_desc = cls.TONE_GUIDANCE.get((tone or 'FRIENDLY').upper(), cls.TONE_GUIDANCE['FRIENDLY'])

        system_instruction = (
            "You are a senior social media copywriter for SocialReach AI. "
            f"Write authentic social media post copy for platform target: {platform}. "
            f"Tone: {tone_desc} Language: {language}. "
            "STRICT COMPLIANCE & GROUNDING RULES: "
            "1. Only mention product names, prices, dates, or claims explicitly present in the Business Context or user prompt. "
            "2. NEVER invent fake discounts, guarantees, medical/legal claims, or prices; use bracketed placeholders like [Insert Offer] if needed. "
            "3. Adapt formatting naturally (Facebook supports conversational storytelling + link context; Instagram prefers scannable lines + clean spacing, max 2,200 chars). "
            "4. Include 5-10 relevant hashtags at the end under a HASHTAGS: line."
        )

        full_prompt = (
            f"Business Context:\n{grounding}\n\n"
            f"Post Topic / Goal:\n{prompt.strip()}\n\n"
            "Return formatted sections:\n"
            "CAPTION:\n<main post caption>\n"
            "CTA:\n<short call to action>\n"
            "HASHTAGS:\n<space-separated #hashtags>"
        )

        try:
            provider = AIEngine.get_provider_for_business(business)
            res = provider.complete(
                prompt=full_prompt,
                system_instruction=system_instruction,
                temperature=0.65,
                max_tokens=550,
            )
            raw = (res.text or '').strip()

            cls._record_usage(business, res)

            caption_body, cta_text, hashtags = cls._parse_caption_response(raw)
            return {
                'success': True,
                'caption': caption_body,
                'cta': cta_text,
                'hashtags': hashtags,
                'raw_text': raw,
                'requires_human_review': True,
            }
        except Exception as exc:
            logger.error("Content Studio AI caption failed: %s", exc)
            return {'success': False, 'error': str(exc), 'requires_human_review': True}

    @classmethod
    def _parse_caption_response(cls, raw: str) -> tuple[str, str, list[str]]:
        caption_lines: list[str] = []
        cta = ''
        hashtag_line = ''
        section = 'caption'

        for line in raw.splitlines():
            stripped = line.strip()
            upper = stripped.upper()
            if upper.startswith('CAPTION:'):
                section = 'caption'
                rest = stripped.split(':', 1)[1].strip()
                if rest:
                    caption_lines.append(rest)
            elif upper.startswith('CTA:'):
                section = 'cta'
                cta = stripped.split(':', 1)[1].strip()
            elif upper.startswith('HASHTAGS:'):
                section = 'hashtags'
                hashtag_line = stripped.split(':', 1)[1].strip()
            else:
                if section == 'caption':
                    caption_lines.append(line)
                elif section == 'cta' and not cta and stripped:
                    cta = stripped
                elif section == 'hashtags':
                    hashtag_line = f"{hashtag_line} {stripped}".strip()

        caption = "\n".join(caption_lines).strip() or raw.strip()
        hashtags = cls._extract_hashtags(hashtag_line or raw)
        return caption, cta, hashtags

    @classmethod
    def rewrite_caption(
        cls,
        *,
        business,
        original_caption: str,
        action: str = 'IMPROVE',
        target_language: str = '',
        platform: str = 'FACEBOOK',
        user=None,
    ) -> dict[str, Any]:
        if not (original_caption or '').strip():
            return {'success': False, 'error': 'Original caption cannot be empty.', 'requires_human_review': True}

        action_key = (action or 'IMPROVE').upper()
        instructions = {
            'IMPROVE': 'Polish clarity, flow, and social engagement while keeping original meaning.',
            'SHORTEN': 'Shorten for mobile readability (under 180 characters when possible) without losing key facts.',
            'EXPAND': 'Expand into a fuller, structured post with helpful context and strong readability.',
            'GRAMMAR': 'Fix grammar, spelling, and punctuation only without changing tone or facts.',
            'TRANSLATE': f'Translate accurately into {target_language or "Bengali"} preserving natural tone.',
            'VARIATIONS': 'Provide 3 distinct social copy variations labeled Variation 1, Variation 2, Variation 3.',
            'HOOKS': 'Generate 5 scroll-stopping opening hook lines tailored to this post topic.',
            'CTAS': 'Suggest 5 clear, persuasive call-to-action closing lines suited to this post.',
        }
        task_inst = instructions.get(action_key, instructions['IMPROVE'])

        system_instruction = (
            f"You are an AI social copy editor for SocialReach AI targeting {platform}. "
            f"Task: {task_inst} "
            "Do not fabricate prices, offers, or statistics not present in the source caption."
        )

        try:
            provider = AIEngine.get_provider_for_business(business)
            res = provider.complete(
                prompt=original_caption.strip(),
                system_instruction=system_instruction,
                temperature=0.55,
                max_tokens=450,
            )
            cls._record_usage(business, res)
            return {
                'success': True,
                'rewritten_text': (res.text or '').strip(),
                'action': action_key,
                'requires_human_review': True,
            }
        except Exception as exc:
            logger.error("Content Studio AI rewrite failed: %s", exc)
            return {'success': False, 'error': str(exc), 'requires_human_review': True}

    @classmethod
    def generate_hashtags(
        cls,
        *,
        business,
        topic: str,
        platform: str = 'INSTAGRAM',
        count: int = 12,
        user=None,
    ) -> dict[str, Any]:
        if not (topic or '').strip():
            return {'success': False, 'error': 'Provide a caption or topic to generate hashtags.', 'requires_human_review': True}

        clamped = max(3, min(int(count or 12), 25))
        grounding = cls._gather_grounding_context(business, topic, include_kb=False)
        system_instruction = (
            "You are a social media hashtag strategist. "
            f"Return exactly {clamped} relevant, non-spammy hashtags for {platform} formatted as #TagName separated by spaces. "
            "Mix niche, industry, and brand-relevant tags without spaces inside tags."
        )

        try:
            provider = AIEngine.get_provider_for_business(business)
            res = provider.complete(
                prompt=f"{grounding}\n\nTopic / Caption:\n{topic.strip()[:800]}",
                system_instruction=system_instruction,
                temperature=0.5,
                max_tokens=200,
            )
            cls._record_usage(business, res)
            tags = cls._extract_hashtags(res.text or '', limit=clamped)
            return {
                'success': True,
                'hashtags': tags,
                'requires_human_review': True,
            }
        except Exception as exc:
            logger.error("Content Studio AI hashtags failed: %s", exc)
            return {'success': False, 'error': str(exc), 'requires_human_review': True}
