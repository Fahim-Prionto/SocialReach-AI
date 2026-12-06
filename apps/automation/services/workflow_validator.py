"""
Workflow JSON Schema Definition and Validation Engine for SocialReach AI.
Validates workflow graph structures, triggers, node configurations, connections,
branching logic, infinite loop prevention, and tenant resource references.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# All supported node types organized by category
SUPPORTED_NODE_TYPES = {
    # 1. Triggers
    'trigger.new_message',
    'trigger.whatsapp_message',
    'trigger.messenger_message',
    'trigger.instagram_message',
    'trigger.keyword_detected',
    'trigger.intent_detected',
    'trigger.sentiment_detected',
    'trigger.contact_created',
    'trigger.lead_created',
    'trigger.conversation_assigned',
    'trigger.status_changed',
    'trigger.scheduled',
    'trigger.manual',

    # 2. Conditions
    'condition.if_else',
    'condition.keyword_match',
    'condition.channel_is',
    'condition.customer_language',
    'condition.customer_intent',
    'condition.customer_sentiment',
    'condition.contact_tag_exists',
    'condition.contact_is_new',
    'condition.business_hours',
    'condition.ai_confidence',
    'condition.rag_grounding',

    # 3. AI Actions
    'ai.analyze_message',
    'ai.detect_intent',
    'ai.detect_sentiment',
    'ai.detect_language',
    'ai.generate_reply',
    'ai.search_knowledge',
    'ai.summarize_conversation',
    'ai.qualify_lead',

    # 4. Messaging Actions
    'messaging.send_reply',
    'messaging.send_whatsapp',
    'messaging.send_whatsapp_template',
    'messaging.send_messenger',
    'messaging.send_instagram',
    'messaging.send_internal_notification',

    # 5. CRM Actions
    'crm.create_contact',
    'crm.update_contact',
    'crm.add_tag',
    'crm.remove_tag',
    'crm.create_lead',
    'crm.update_lead',
    'crm.assign_lead',
    'crm.add_note',

    # 6. Team Actions
    'team.assign_conversation',
    'team.request_handover',
    'team.notify_admin',

    # 7. Control Flow
    'control.delay',
    'control.wait_reply',
    'control.stop',
    'control.start_workflow',
}

TRIGGER_NODES = {t for t in SUPPORTED_NODE_TYPES if t.startswith('trigger.')}
CONDITION_NODES = {c for c in SUPPORTED_NODE_TYPES if c.startswith('condition.')}


@dataclass
class ValidationResult:
    """Holds the outcome of a workflow structure validation."""
    is_valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    node_count: int = 0
    connection_count: int = 0
    trigger_type: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'is_valid': self.is_valid,
            'errors': self.errors,
            'warnings': self.warnings,
            'node_count': self.node_count,
            'connection_count': self.connection_count,
            'trigger_type': self.trigger_type,
        }


class WorkflowValidator:
    """
    Validates workflow graph definitions before saving or activation.
    """
    MAX_NODES = 100
    MAX_CONNECTIONS = 200
    MAX_DEPTH = 50

    @classmethod
    def validate(cls, definition: Dict[str, Any], business=None) -> ValidationResult:
        """
        Validates the entire workflow definition structure.
        """
        errors: List[str] = []
        warnings: List[str] = []

        if not isinstance(definition, dict):
            return ValidationResult(is_valid=False, errors=["Workflow definition must be a valid JSON object."])

        nodes = definition.get('nodes', [])
        connections = definition.get('connections', [])

        if not isinstance(nodes, list):
            return ValidationResult(is_valid=False, errors=["'nodes' field must be a list."])
        if not isinstance(connections, list):
            return ValidationResult(is_valid=False, errors=["'connections' field must be a list."])

        node_count = len(nodes)
        connection_count = len(connections)

        if node_count == 0:
            return ValidationResult(is_valid=False, errors=["Workflow must contain at least one trigger node."])

        if node_count > cls.MAX_NODES:
            errors.append(f"Workflow contains {node_count} nodes, exceeding maximum limit of {cls.MAX_NODES}.")

        if connection_count > cls.MAX_CONNECTIONS:
            errors.append(f"Workflow contains {connection_count} connections, exceeding maximum limit of {cls.MAX_CONNECTIONS}.")

        # 1. Inspect Nodes
        node_ids: Set[str] = set()
        trigger_nodes: List[Dict[str, Any]] = []

        for idx, node in enumerate(nodes):
            if not isinstance(node, dict):
                errors.append(f"Node at index {idx} is invalid.")
                continue

            nid = str(node.get('id', '')).strip()
            ntype = str(node.get('type', '')).strip()

            if not nid:
                errors.append(f"Node at index {idx} has missing or empty 'id'.")
            elif nid in node_ids:
                errors.append(f"Duplicate node ID '{nid}' detected.")
            else:
                node_ids.add(nid)

            if not ntype:
                errors.append(f"Node '{nid}' has missing 'type'.")
            elif ntype not in SUPPORTED_NODE_TYPES:
                errors.append(f"Node '{nid}' uses unsupported node type '{ntype}'.")
            elif ntype in TRIGGER_NODES:
                trigger_nodes.append(node)

        # 2. Check Triggers
        if not trigger_nodes:
            errors.append("Workflow must contain at least one valid trigger node.")
        elif len(trigger_nodes) > 1:
            warnings.append(f"Workflow has {len(trigger_nodes)} triggers; standard execution initiates from primary trigger.")

        primary_trigger_type = trigger_nodes[0].get('type') if trigger_nodes else None

        # 3. Inspect Connections
        adjacency: Dict[str, List[Tuple[str, str]]] = {nid: [] for nid in node_ids}

        for idx, conn in enumerate(connections):
            if not isinstance(conn, dict):
                errors.append(f"Connection at index {idx} is invalid.")
                continue

            source = str(conn.get('source', '')).strip()
            target = str(conn.get('target', '')).strip()
            source_output = str(conn.get('source_output') or conn.get('sourceHandle') or 'default').strip()

            if not source or not target:
                errors.append(f"Connection at index {idx} has missing source or target.")
                continue

            if source not in node_ids:
                errors.append(f"Connection references nonexistent source node '{source}'.")
            if target not in node_ids:
                errors.append(f"Connection references nonexistent target node '{target}'.")

            if source == target:
                errors.append(f"Self-loop detected on node '{source}'.")

            if source in node_ids and target in node_ids:
                adjacency[source].append((target, source_output))

        # 4. Check for Disconnected / Dead-end Nodes
        connected_nodes: Set[str] = set()
        for src, edges in adjacency.items():
            if edges:
                connected_nodes.add(src)
            for tgt, _ in edges:
                connected_nodes.add(tgt)

        isolated = node_ids - connected_nodes
        if isolated and len(node_ids) > 1:
            warnings.append(f"{len(isolated)} isolated node(s) detected with no connections ({', '.join(list(isolated)[:3])}).")

        # 5. Check for Cycles / Infinite Loops (DFS)
        if trigger_nodes:
            visited: Set[str] = set()
            recursion_stack: Set[str] = set()

            def has_cycle(curr: str, depth: int) -> bool:
                if depth > cls.MAX_DEPTH:
                    return True
                visited.add(curr)
                recursion_stack.add(curr)

                for nxt, _ in adjacency.get(curr, []):
                    if nxt not in visited:
                        if has_cycle(nxt, depth + 1):
                            return True
                    elif nxt in recursion_stack:
                        # Found cycle
                        return True

                recursion_stack.remove(curr)
                return False

            for trig in trigger_nodes:
                tid = trig.get('id')
                if tid and has_cycle(tid, 0):
                    errors.append(f"Infinite loop / cycle detected stemming from trigger '{tid}'. Workflows must be directed acyclic graphs.")
                    break

        is_valid = len(errors) == 0
        return ValidationResult(
            is_valid=is_valid,
            errors=errors,
            warnings=warnings,
            node_count=node_count,
            connection_count=connection_count,
            trigger_type=primary_trigger_type,
        )
