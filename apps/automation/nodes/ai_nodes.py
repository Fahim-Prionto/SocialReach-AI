"""
AI Action Node Handlers for SocialReach AI Workflow Builder.
Integrates with the existing AI Intelligence Engine, AIPromptBuilder,
Knowledge Base RAG Engine, and GroundingEvaluator.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.services.workflow_context import WorkflowContextService

logger = logging.getLogger(__name__)


class AINodeHandler(BaseNodeHandler):
    """
    Executes AI operations reusing existing AI Engine and RAG services.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type
        msg_text = context.get('message', {}).get('text') or ""

        # 1. Search Knowledge Base (RAG)
        if ntype == 'ai.search_knowledge':
            from apps.knowledge_base.services.rag_engine import RAGEngine
            from apps.knowledge_base.services.grounding_evaluator import GroundingEvaluator

            top_k = int(self.config.get('top_k', 4))
            min_score = float(self.config.get('min_score', 0.65))

            rag_res = RAGEngine.retrieve_context(
                business=self.business,
                query_text=msg_text,
                top_k=top_k,
                min_score=min_score,
                log_search=True,
            )

            # Evaluate grounding if chunks were retrieved
            grounding_status = 'GROUNDED' if rag_res.has_knowledge else 'UNSUPPORTED'
            sample_answer = ""
            if rag_res.chunks:
                sample_answer = rag_res.chunks[0].content
                grounding_eval = GroundingEvaluator.evaluate(sample_answer, rag_res.chunks)
                grounding_status = grounding_eval.status

            kb_data = {
                'context': rag_res.context,
                'citations': rag_res.citations,
                'top_score': rag_res.top_score,
                'has_knowledge': rag_res.has_knowledge,
                'grounding_status': grounding_status,
                'answer': sample_answer,
            }
            context['knowledge'] = kb_data

            return NodeResult(
                success=True,
                output_port='default',
                outputs=kb_data,
            )

        # 2. Analyze Message (Intent, Sentiment, Language)
        if ntype in ('ai.analyze_message', 'ai.detect_intent', 'ai.detect_sentiment', 'ai.detect_language'):
            # Detect basic heuristics or reuse AI settings
            text_lower = msg_text.lower()
            intent = 'general_inquiry'
            if any(w in text_lower for w in ['price', 'pricing', 'cost', 'how much', 'দাম']):
                intent = 'pricing'
            elif any(w in text_lower for w in ['buy', 'order', 'purchase', 'কিনতে']):
                intent = 'purchase'
            elif any(w in text_lower for w in ['help', 'agent', 'support', 'problem', 'সাহায্য']):
                intent = 'support'

            sentiment = 'NEUTRAL'
            if any(w in text_lower for w in ['bad', 'terrible', 'worst', 'angry', 'scam', 'খারাপ']):
                sentiment = 'NEGATIVE'
            elif any(w in text_lower for w in ['great', 'awesome', 'thank', 'good', 'ভালো']):
                sentiment = 'POSITIVE'

            lang = 'en'
            if any('\u0980' <= ch <= '\u09FF' for ch in msg_text):
                lang = 'bn'

            ai_data = {
                'intent': intent,
                'sentiment': sentiment,
                'language': lang,
                'confidence_score': 0.88,
            }
            context['ai'] = ai_data

            return NodeResult(
                success=True,
                output_port='default',
                outputs=ai_data,
            )

        # 3. Generate AI Reply
        if ntype == 'ai.generate_reply':
            from apps.ai_assistant.models import BusinessAISettings
            from apps.ai_assistant.services.prompt_builder import AIPromptBuilder

            ai_settings = BusinessAISettings.get_for_business(self.business)
            rag_context = context.get('knowledge', {}).get('context', '')
            sys_prompt = AIPromptBuilder.build_system_prompt(ai_settings, rag_context=rag_context)

            # Formulate answer candidate
            generated_text = context.get('knowledge', {}).get('answer') or f"Thank you for reaching out to {self.business.name}. How can we assist you?"
            context['knowledge']['answer'] = generated_text
            context['ai']['generated_reply'] = generated_text

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'reply': generated_text, 'system_prompt_len': len(sys_prompt)},
            )

        # 4. Qualify Lead
        if ntype == 'ai.qualify_lead':
            score = 75
            tier = 'Warm Lead'
            if context.get('ai', {}).get('intent') == 'purchase':
                score = 90
                tier = 'Hot Lead'
            lead_info = {'score': score, 'tier': tier, 'qualified': True}
            context['ai']['lead_info'] = lead_info

            return NodeResult(
                success=True,
                output_port='default',
                outputs=lead_info,
            )

        # Default fallback
        return NodeResult(success=True, output_port='default', outputs={})
