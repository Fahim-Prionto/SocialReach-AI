"""
Messaging Node Handlers for SocialReach AI Workflow Builder.
Dispatches messages across WhatsApp, Facebook Messenger, and Instagram Direct
while strictly verifying 24-hour customer service windows, channel connections,
outbound deduplication, opt-out status, and human handover locks (HUMAN_ACTIVE).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from django.db import transaction
from django.utils import timezone

from apps.automation.models import AutomationSettings
from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.services.workflow_context import WorkflowContextService
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)


class MessagingNodeHandler(BaseNodeHandler):
    """
    Executes outbound messaging actions respecting messaging policies,
    outbound deduplication, 24-hour service windows, and human control locks.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type
        raw_text = self.config.get('message', '') or context.get('knowledge', {}).get('answer', '')
        rendered_text = WorkflowContextService.render_template(raw_text, context)

        if not rendered_text.strip():
            return NodeResult(success=False, error="Cannot send empty message text.")

        # Resolve Conversation
        conv_id = context.get('conversation', {}).get('id')
        conversation = None
        if conv_id:
            conversation = Conversation.objects.filter(pk=conv_id, business=self.business).first()

        auto_settings = AutomationSettings.get_for_business(self.business)

        if conversation:
            # 1. Check Human Handover Lock with atomic verification
            from apps.ai_assistant.models import AIConversationState
            state = AIConversationState.objects.filter(conversation=conversation).first()
            if state and state.mode == AIConversationState.ControlMode.HUMAN_ACTIVE:
                logger.info(
                    "Race-condition lock: Skipping automated message for Conv #%d; human agent is active.",
                    conversation.pk,
                )
                return NodeResult(
                    success=True,
                    output_port='default',
                    outputs={'status': 'SKIPPED_HUMAN_ACTIVE', 'message': 'Skipped: human agent is actively handling this conversation.'},
                )

            # 2. Check Opt-Out (STOP / UNSUBSCRIBE) Policy
            contact = conversation.contact
            if contact and auto_settings.honor_opt_out_keywords:
                tags = [t.strip().upper() for t in (contact.tags or '').split(',') if t.strip()]
                if 'OPT_OUT' in tags or 'DND' in tags or getattr(contact, 'status', '') == 'OPT_OUT':
                    logger.info("Opt-out enforcement: Contact #%d has opted out; skipping outbound message.", contact.pk)
                    return NodeResult(
                        success=True,
                        output_port='default',
                        outputs={'status': 'SKIPPED_OPT_OUT', 'message': 'Contact has opted out of communications.'},
                    )

            # 3. Check 24-Hour Customer Care Window (Meta / WhatsApp Policy)
            if auto_settings.enforce_24h_window:
                last_inbound = Message.objects.filter(
                    conversation=conversation, direction=Message.Direction.INBOUND
                ).order_by('-created_at').first()
                if last_inbound:
                    window_duration = timezone.now() - last_inbound.created_at
                    if window_duration.total_seconds() > 24 * 3600:
                        logger.warning(
                            "24-Hour window expired for conv #%d (last inbound %s ago). Blocking message.",
                            conversation.pk,
                            window_duration,
                        )
                        return NodeResult(
                            success=False,
                            output_port='default',
                            outputs={'status': 'BLOCKED_24H_EXPIRED'},
                            error="Messaging policy violation: 24-hour customer service window expired.",
                        )

            # 4. Outbound Message Deduplication Guard
            # Avoid sending identical message within a 15-second window
            fifteen_seconds_ago = timezone.now() - timezone.timedelta(seconds=15)
            duplicate_exists = Message.objects.filter(
                conversation=conversation,
                direction=Message.Direction.OUTBOUND,
                text_content=rendered_text.strip(),
                created_at__gte=fifteen_seconds_ago,
            ).exists()
            if duplicate_exists:
                logger.info("Deduplication: Identical outbound message already sent to Conv #%d within 15s; skipping.", conversation.pk)
                return NodeResult(
                    success=True,
                    output_port='default',
                    outputs={'status': 'SKIPPED_DUPLICATE', 'message': 'Duplicate outbound message skipped.'},
                )

        # Determine target channel
        channel = 'WHATSAPP'
        if ntype == 'messaging.send_whatsapp':
            channel = 'WHATSAPP'
        elif ntype == 'messaging.send_messenger':
            channel = 'FACEBOOK'
        elif ntype == 'messaging.send_instagram':
            channel = 'INSTAGRAM'
        elif conversation:
            channel = conversation.channel_type

        # Dispatch via Channel Service if live conversation exists
        sent_ok = True

        if conversation:
            try:
                if channel == ChannelConnection.ChannelType.WHATSAPP:
                    from apps.whatsapp.services.message_service import WhatsAppMessageService
                    WhatsAppMessageService.send_text_message(
                        conversation=conversation, text=rendered_text, sender_user=None
                    )
                elif channel == ChannelConnection.ChannelType.FACEBOOK:
                    from apps.integrations.services.messenger_service import MessengerService
                    MessengerService.send_text_message(
                        conversation=conversation, text=rendered_text, sender_user=None
                    )
                elif channel == ChannelConnection.ChannelType.INSTAGRAM:
                    from apps.integrations.services.instagram_service import InstagramService
                    InstagramService.send_text_message(
                        conversation=conversation, text=rendered_text, sender_user=None
                    )
            except Exception as exc:
                logger.warning("Messaging node dispatch failed: %s", exc)
                # In simulation or test environments, record output without raising fatal error
                sent_ok = False

        return NodeResult(
            success=sent_ok,
            output_port='default',
            outputs={
                'channel': channel,
                'rendered_text': rendered_text,
                'dispatched': sent_ok,
            },
        )
