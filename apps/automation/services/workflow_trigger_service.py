"""
Workflow Trigger Service for SocialReach AI Automation.
Dispatches incoming events (new messages, keyword matches, contact creation, status changes)
to matching active workflows belonging to the event's tenant.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from apps.automation.models import Workflow, WorkflowExecution
from apps.automation.services.workflow_executor import WorkflowExecutionEngine
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)


class WorkflowTriggerService:
    """
    Evaluates incoming events and triggers corresponding active workflows.
    """

    @classmethod
    def dispatch_message_event(cls, message: Message) -> List[WorkflowExecution]:
        """
        Evaluates inbound messages against active tenant workflows.
        """
        business = message.business
        conversation = message.conversation
        contact = conversation.contact if conversation else None
        channel = conversation.channel_type if conversation else 'WHATSAPP'
        msg_text = (getattr(message, 'text_content', None) or getattr(message, 'content', None) or "").strip()

        # Find candidate active workflows for this business
        active_workflows = Workflow.objects.filter(
            business=business,
            status=Workflow.Status.ACTIVE,
            is_template=False,
        )

        executions: List[WorkflowExecution] = []

        for wf in active_workflows:
            ttype = wf.trigger_type
            should_run = False

            if ttype == Workflow.TriggerType.NEW_MESSAGE:
                should_run = True
            elif ttype == Workflow.TriggerType.WHATSAPP_MESSAGE and channel == 'WHATSAPP':
                should_run = True
            elif ttype == Workflow.TriggerType.MESSENGER_MESSAGE and channel == 'FACEBOOK':
                should_run = True
            elif ttype == Workflow.TriggerType.INSTAGRAM_MESSAGE and channel == 'INSTAGRAM':
                should_run = True
            elif ttype == Workflow.TriggerType.KEYWORD_DETECTED:
                # Check keywords in workflow definition trigger config
                definition = wf.workflow_definition or {}
                trigger_node = next((n for n in definition.get('nodes', []) if n.get('type') == ttype), None)
                if trigger_node:
                    kws = trigger_node.get('config', {}).get('keywords', '')
                    kw_list = [k.strip().lower() for k in kws.split(',') if k.strip()]
                    if any(kw in msg_text.lower() for kw in kw_list):
                        should_run = True

            if should_run:
                idempotency_key = f"wf_{wf.id}_msg_{message.id}"
                try:
                    execution = WorkflowExecutionEngine.execute_workflow(
                        workflow=wf,
                        conversation=conversation,
                        contact=contact,
                        message=message,
                        channel=channel,
                        trigger_event_id=str(message.id),
                        idempotency_key=idempotency_key,
                    )
                    executions.append(execution)
                except Exception as exc:
                    logger.exception("Failed executing workflow #%d for message #%d: %s", wf.id, message.id, exc)

        return executions

    @classmethod
    def dispatch_contact_created_event(cls, contact) -> List[WorkflowExecution]:
        """
        Triggers workflows configured for new contact creation.
        """
        business = contact.business
        active_workflows = Workflow.objects.filter(
            business=business,
            status=Workflow.Status.ACTIVE,
            trigger_type=Workflow.TriggerType.CONTACT_CREATED,
            is_template=False,
        )

        executions: List[WorkflowExecution] = []
        for wf in active_workflows:
            idempotency_key = f"wf_{wf.id}_contact_{contact.id}"
            try:
                execution = WorkflowExecutionEngine.execute_workflow(
                    workflow=wf,
                    contact=contact,
                    trigger_event_id=str(contact.id),
                    idempotency_key=idempotency_key,
                )
                executions.append(execution)
            except Exception as exc:
                logger.exception("Failed triggering contact creation workflow #%d: %s", wf.id, exc)

        return executions
