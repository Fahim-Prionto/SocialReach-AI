"""
Team Action Node Handlers for SocialReach AI Workflow Builder.
Handles human handover, conversation assignment, and staff notifications.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from django.utils import timezone
from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.services.workflow_context import WorkflowContextService
from apps.unified_inbox.models import Conversation

logger = logging.getLogger(__name__)


class TeamNodeHandler(BaseNodeHandler):
    """
    Executes team coordination actions and manages the human handover boundary.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type
        conv_id = context.get('conversation', {}).get('id')
        conversation = None
        if conv_id:
            conversation = Conversation.objects.filter(pk=conv_id, business=self.business).first()

        # 1. Request Human Handover
        if ntype == 'team.request_handover':
            reason_raw = self.config.get('reason', 'Automated workflow requested human handover.')
            reason = WorkflowContextService.render_template(reason_raw, context)

            if conversation:
                from apps.ai_assistant.models import AIConversationState
                state, _ = AIConversationState.objects.get_or_create(
                    conversation=conversation,
                    business=self.business,
                )
                state.trigger_handover(reason)
                # Escalate conversation priority
                if conversation.priority != Conversation.Priority.URGENT:
                    conversation.priority = Conversation.Priority.HIGH
                    conversation.save(update_fields=['priority', 'updated_at'])

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'handover_requested': True, 'reason': reason},
            )

        # 2. Assign Conversation
        if ntype == 'team.assign_conversation':
            assigned_user_id = self.config.get('user_id')
            if conversation and assigned_user_id:
                conversation.assigned_to_id = assigned_user_id
                conversation.save(update_fields=['assigned_to', 'updated_at'])

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'assigned_user_id': assigned_user_id},
            )

        # 3. Notify Admin / Team
        if ntype in ('team.notify_admin', 'messaging.send_internal_notification'):
            raw_msg = self.config.get('message', 'Automation notification.')
            msg = WorkflowContextService.render_template(raw_msg, context)
            logger.info("Automation internal alert for business #%s: %s", getattr(self.business, 'pk', None), msg)

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'notified': True, 'alert_message': msg},
            )

        return NodeResult(success=True, output_port='default', outputs={})
