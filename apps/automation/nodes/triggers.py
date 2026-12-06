"""
Trigger Node Handlers for SocialReach AI Workflow Builder.
Validates incoming events against trigger node criteria (channel, keywords, intent, etc.).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from apps.automation.nodes.base import BaseNodeHandler, NodeResult

logger = logging.getLogger(__name__)


class TriggerNodeHandler(BaseNodeHandler):
    """Base handler for trigger nodes."""

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        # Triggers validate entry criteria
        allowed_channels = self.config.get('channels', [])
        current_channel = context.get('conversation', {}).get('channel') or context.get('channel')

        if allowed_channels and current_channel:
            if current_channel.upper() not in [c.upper() for c in allowed_channels]:
                return NodeResult(
                    success=False,
                    error=f"Channel '{current_channel}' not in allowed channels {allowed_channels}."
                )

        keywords_str = self.config.get('keywords', '')
        if keywords_str:
            kw_list = [k.strip().lower() for k in keywords_str.split(',') if k.strip()]
            msg_text = (context.get('message', {}).get('text') or "").lower()
            if not any(kw in msg_text for kw in kw_list):
                return NodeResult(
                    success=False,
                    error="Message does not match trigger keywords."
                )

        return NodeResult(
            success=True,
            output_port='default',
            outputs={'triggered_at': context.get('timestamp') or 'now'},
        )
