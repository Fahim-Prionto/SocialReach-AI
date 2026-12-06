"""
Workflow Execution Context & Variable Interpolation Engine.
Provides secure, sandboxed evaluation of context variables like {{contact.name}},
{{message.text}}, {{knowledge.answer}}, etc., without executing arbitrary code.
"""
from __future__ import annotations

import html
import logging
import re
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class WorkflowContextService:
    """
    Manages execution runtime variables and securely interpolates template strings.
    """
    VARIABLE_PATTERN = re.compile(r'\{\{\s*([a-zA-Z0-9_\.]+)\s*\}\}')

    # Blocked tokens to prevent access to internals
    FORBIDDEN_TOKENS = {'__', 'mro', 'subclasses', 'globals', 'builtins', 'eval', 'exec'}

    @classmethod
    def resolve_variable(cls, path: str, context: Dict[str, Any]) -> Any:
        """
        Safely navigates dot-separated paths in context dictionary.
        Example: 'contact.name' -> context['contact']['name']
        """
        if not path or any(token in path for token in cls.FORBIDDEN_TOKENS):
            return ""

        parts = path.strip().split('.')
        current = context

        for part in parts:
            if isinstance(current, dict):
                current = current.get(part)
            elif hasattr(current, part):
                # Only allow public, non-callable attributes
                val = getattr(current, part)
                if callable(val):
                    return ""
                current = val
            else:
                return ""

            if current is None:
                return ""

        return current

    @classmethod
    def render_template(cls, text: str, context: Dict[str, Any], escape_html: bool = False) -> str:
        """
        Replaces {{variable.path}} occurrences in `text` with resolved context values.
        """
        if not text:
            return ""

        def replacer(match: re.Match) -> str:
            var_path = match.group(1)
            val = cls.resolve_variable(var_path, context)
            if val is None:
                return ""
            val_str = str(val)
            return html.escape(val_str) if escape_html else val_str

        return cls.VARIABLE_PATTERN.sub(replacer, text)

    @classmethod
    def build_initial_context(
        cls,
        business,
        conversation=None,
        contact=None,
        message=None,
        extra_vars: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Constructs standardized execution context for a workflow run.
        """
        ctx: Dict[str, Any] = {
            'business': {
                'id': getattr(business, 'id', None),
                'name': getattr(business, 'name', ''),
                'email': getattr(business, 'email', ''),
            },
            'contact': {},
            'conversation': {},
            'message': {},
            'ai': {},
            'knowledge': {},
            'system': {},
        }

        if contact:
            ctx['contact'] = {
                'id': contact.id,
                'name': contact.full_name or 'Valued Customer',
                'phone': contact.phone_number or '',
                'email': contact.email or '',
                'status': contact.status,
                'tags': [t.strip() for t in contact.tags.split(',') if t.strip()] if getattr(contact, 'tags', None) else [],
            }

        if conversation:
            ctx['conversation'] = {
                'id': conversation.id,
                'channel': conversation.channel_type,
                'status': conversation.status,
                'priority': conversation.priority,
                'subject': getattr(conversation, 'subject', ''),
            }

        if message:
            ctx['message'] = {
                'id': getattr(message, 'id', None),
                'text': getattr(message, 'text_content', '') or getattr(message, 'content', '') or getattr(message, 'text', ''),
                'direction': getattr(message, 'direction', 'INBOUND'),
                'type': getattr(message, 'message_type', 'TEXT'),
            }

        if extra_vars:
            for k, v in extra_vars.items():
                if isinstance(v, dict) and k in ctx:
                    ctx[k].update(v)
                else:
                    ctx[k] = v

        return ctx
