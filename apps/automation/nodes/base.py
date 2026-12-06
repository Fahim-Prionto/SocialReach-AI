"""
Base Node Handler for SocialReach AI Workflow Builder.
Defines interface, input/output data structures, and execution contracts for all workflow nodes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class NodeResult:
    """Outcome of a single node's execution."""
    success: bool
    output_port: str = 'default'  # 'default', 'true', 'false', or custom branch
    outputs: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    is_paused: bool = False  # e.g. delay node or waiting for external event
    pause_duration_seconds: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'success': self.success,
            'output_port': self.output_port,
            'outputs': self.outputs,
            'error': self.error,
            'is_paused': self.is_paused,
            'pause_duration_seconds': self.pause_duration_seconds,
        }


class BaseNodeHandler:
    """
    Abstract base class for all node executors.
    """
    node_type: str = "base"

    def __init__(self, node_data: Dict[str, Any], business, workflow, execution=None):
        self.node_data = node_data
        self.node_id = str(node_data.get('id', ''))
        self.config = node_data.get('config') or node_data.get('data') or {}
        self.business = business
        self.workflow = workflow
        self.execution = execution

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        """
        Executes node logic using provided context.
        Must return NodeResult.
        """
        raise NotImplementedError("Subclasses must implement execute()")
