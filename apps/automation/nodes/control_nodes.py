"""
Control Flow Node Handlers for SocialReach AI Workflow Builder.
Handles delays, pause-and-resume schedules, wait states, and execution termination.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from apps.automation.nodes.base import BaseNodeHandler, NodeResult

logger = logging.getLogger(__name__)


class ControlNodeHandler(BaseNodeHandler):
    """
    Executes flow control logic: delays, halts, and sub-workflow triggers.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type

        # 1. Durable Delay Node
        if ntype == 'control.delay':
            duration = int(self.config.get('duration', 5))
            unit = self.config.get('unit', 'minutes').lower()

            multipliers = {
                'seconds': 1,
                'minutes': 60,
                'hours': 3600,
                'days': 86400,
            }
            total_seconds = duration * multipliers.get(unit, 60)

            return NodeResult(
                success=True,
                output_port='default',
                is_paused=True,
                pause_duration_seconds=total_seconds,
                outputs={'delayed_seconds': total_seconds, 'unit': unit, 'duration': duration},
            )

        # 2. Wait for Customer Reply
        if ntype == 'control.wait_reply':
            timeout_hours = int(self.config.get('timeout_hours', 24))
            total_seconds = timeout_hours * 3600
            return NodeResult(
                success=True,
                output_port='default',
                is_paused=True,
                pause_duration_seconds=total_seconds,
                outputs={'waiting_for': 'customer_reply', 'timeout_seconds': total_seconds},
            )

        # 3. Stop Workflow
        if ntype == 'control.stop':
            return NodeResult(
                success=True,
                output_port='stop',
                outputs={'stopped': True},
            )

        return NodeResult(success=True, output_port='default', outputs={})
