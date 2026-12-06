"""
Node Handler Factory and Registry for SocialReach AI Automation.
"""
from __future__ import annotations

from typing import Any, Dict, Type

from apps.automation.nodes.ai_nodes import AINodeHandler
from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.nodes.conditions import ConditionNodeHandler
from apps.automation.nodes.control_nodes import ControlNodeHandler
from apps.automation.nodes.crm_nodes import CRMNodeHandler
from apps.automation.nodes.messaging_nodes import MessagingNodeHandler
from apps.automation.nodes.team_nodes import TeamNodeHandler
from apps.automation.nodes.triggers import TriggerNodeHandler


def get_node_handler(node_data: Dict[str, Any], business, workflow, execution=None) -> BaseNodeHandler:
    """
    Instantiates the matching node handler based on node_data['type'].
    """
    ntype = node_data.get('type', '')

    handler_cls: Type[BaseNodeHandler]
    if ntype.startswith('trigger.'):
        handler_cls = TriggerNodeHandler
    elif ntype.startswith('condition.'):
        handler_cls = ConditionNodeHandler
    elif ntype.startswith('ai.'):
        handler_cls = AINodeHandler
    elif ntype.startswith('messaging.'):
        handler_cls = MessagingNodeHandler
    elif ntype.startswith('crm.'):
        handler_cls = CRMNodeHandler
    elif ntype.startswith('team.'):
        handler_cls = TeamNodeHandler
    elif ntype.startswith('control.'):
        handler_cls = ControlNodeHandler
    else:
        handler_cls = BaseNodeHandler

    handler = handler_cls(node_data=node_data, business=business, workflow=workflow, execution=execution)
    handler.node_type = ntype
    return handler


__all__ = [
    'BaseNodeHandler',
    'NodeResult',
    'get_node_handler',
]
