"""
Condition Node Handlers for SocialReach AI Workflow Builder.
Evaluates branching conditions (keywords, channels, grounding, tags, business hours, AI confidence)
and directs execution down 'true' or 'false' output ports.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict

from django.utils import timezone
from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.services.workflow_context import WorkflowContextService

logger = logging.getLogger(__name__)


class ConditionNodeHandler(BaseNodeHandler):
    """
    Evaluates condition logic and routes to 'true' or 'false' output handle.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type

        # 1. RAG Grounding Check
        if ntype == 'condition.rag_grounding':
            grounding_status = (
                context.get('knowledge', {}).get('grounding_status') or
                context.get('ai', {}).get('grounding_status') or
                'UNSUPPORTED'
            )
            min_status = self.config.get('minimum_status', 'GROUNDED')
            is_satisfied = (grounding_status == min_status)
            return NodeResult(
                success=True,
                output_port='true' if is_satisfied else 'false',
                outputs={'grounding_status': grounding_status, 'satisfied': is_satisfied},
            )

        # 2. Keyword Match
        if ntype == 'condition.keyword_match':
            keywords_str = self.config.get('keywords', '')
            msg_text = (context.get('message', {}).get('text') or "").lower()
            kw_list = [k.strip().lower() for k in keywords_str.split(',') if k.strip()]
            matches = any(kw in msg_text for kw in kw_list) if kw_list else True
            return NodeResult(
                success=True,
                output_port='true' if matches else 'false',
                outputs={'matched': matches},
            )

        # 3. Channel Is
        if ntype == 'condition.channel_is':
            target_channel = self.config.get('channel', 'WHATSAPP').upper()
            curr_channel = (context.get('conversation', {}).get('channel') or '').upper()
            is_match = (target_channel == curr_channel)
            return NodeResult(
                success=True,
                output_port='true' if is_match else 'false',
                outputs={'channel': curr_channel, 'matched': is_match},
            )

        # 4. Contact Is New
        if ntype == 'condition.contact_is_new':
            contact_status = context.get('contact', {}).get('status', 'NEW')
            is_new = (contact_status == 'NEW')
            return NodeResult(
                success=True,
                output_port='true' if is_new else 'false',
                outputs={'is_new': is_new},
            )

        # 5. Contact Tag Exists
        if ntype == 'condition.contact_tag_exists':
            target_tag = self.config.get('tag', '').strip().lower()
            tags = [t.lower() for t in context.get('contact', {}).get('tags', [])]
            has_tag = target_tag in tags
            return NodeResult(
                success=True,
                output_port='true' if has_tag else 'false',
                outputs={'has_tag': has_tag},
            )

        # 6. Customer Language
        if ntype == 'condition.customer_language':
            target_lang = self.config.get('language', 'en').lower()
            curr_lang = (context.get('ai', {}).get('language') or 'en').lower()
            matches = (target_lang == curr_lang)
            return NodeResult(
                success=True,
                output_port='true' if matches else 'false',
                outputs={'language': curr_lang, 'matched': matches},
            )

        # 7. Customer Intent
        if ntype == 'condition.customer_intent':
            target_intent = self.config.get('intent', '').strip().lower()
            curr_intent = (context.get('ai', {}).get('intent') or '').strip().lower()
            matches = (target_intent == curr_intent)
            return NodeResult(
                success=True,
                output_port='true' if matches else 'false',
                outputs={'intent': curr_intent, 'matched': matches},
            )

        # 8. Business Hours
        if ntype == 'condition.business_hours':
            now = timezone.now()
            # Standard Monday(0) - Friday(4), 9 AM to 6 PM
            is_weekday = now.weekday() < 5
            is_work_hours = 9 <= now.hour < 18
            in_hours = is_weekday and is_work_hours
            return NodeResult(
                success=True,
                output_port='true' if in_hours else 'false',
                outputs={'within_business_hours': in_hours},
            )

        # 9. AI Confidence
        if ntype == 'condition.ai_confidence':
            threshold = float(self.config.get('threshold', 0.70))
            score = float(context.get('ai', {}).get('confidence_score', 0.0))
            passed = score >= threshold
            return NodeResult(
                success=True,
                output_port='true' if passed else 'false',
                outputs={'score': score, 'passed': passed},
            )

        # 10. General If / Else
        var_path = self.config.get('variable', '')
        op = self.config.get('operator', 'equals')
        expected_val = str(self.config.get('value', '')).strip().lower()

        actual_val = str(WorkflowContextService.resolve_variable(var_path, context)).strip().lower()

        is_true = False
        if op == 'equals':
            is_true = (actual_val == expected_val)
        elif op == 'not_equals':
            is_true = (actual_val != expected_val)
        elif op == 'contains':
            is_true = (expected_val in actual_val)
        elif op == 'starts_with':
            is_true = actual_val.startswith(expected_val)
        elif op == 'is_empty':
            is_true = not bool(actual_val)
        elif op == 'is_not_empty':
            is_true = bool(actual_val)

        return NodeResult(
            success=True,
            output_port='true' if is_true else 'false',
            outputs={'evaluated': is_true, 'actual': actual_val},
        )
