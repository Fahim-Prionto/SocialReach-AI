"""
Human Handover Service for SocialReach AI.
Evaluates escalation conditions and safely routes conversations from autonomous/AI
mode to human agent intervention.
"""
from __future__ import annotations

import logging
from typing import Optional, Tuple

from django.utils import timezone

from apps.ai_assistant.models import AIConversationState, BusinessAISettings
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)


class AIHandoverService:
    """Manages AI-to-Human and Human-to-AI conversation control transitions."""

    @classmethod
    def evaluate_handover_need(
        cls,
        conversation: Conversation,
        message_text: str,
        detected_intent: str,
        detected_sentiment: str,
        intent_confidence: float,
        ai_settings: BusinessAISettings,
    ) -> Tuple[bool, Optional[str]]:
        """
        Evaluate if a message warrants automatic human handover based on business rules.

        Returns:
            (requires_handover: bool, reason: Optional[str])
        """
        if not ai_settings.human_handover_enabled:
            return False, None

        lower_text = message_text.lower()

        # 1. Customer explicitly requested a human
        if detected_intent == 'HUMAN_ASSISTANCE_REQUEST':
            return True, "CUSTOMER_REQUESTED_HUMAN"

        # 2. Escalation keyword detection
        if ai_settings.escalation_keywords:
            for kw in ai_settings.escalation_keywords:
                clean_kw = str(kw).strip().lower()
                if clean_kw and clean_kw in lower_text:
                    return True, f"ESCALATION_KEYWORD_MATCH: '{clean_kw}'"

        # 3. Sentiment is URGENT
        if detected_sentiment == 'URGENT':
            return True, "URGENT_SENTIMENT_DETECTED"

        # 4. Restricted topic in customer message
        if ai_settings.restricted_topics:
            for topic in ai_settings.restricted_topics:
                clean_top = str(topic).strip().lower()
                if clean_top and clean_top in lower_text:
                    return True, f"RESTRICTED_TOPIC_INQUIRY: '{clean_top}'"

        # 5. Low confidence on critical intent (e.g. Complaint / Refund)
        if detected_intent in ('COMPLAINT', 'REFUND_REQUEST') and intent_confidence < (ai_settings.confidence_threshold or 0.70):
            return True, f"UNRESOLVED_CRITICAL_INTENT: {detected_intent}"

        return False, None

    @classmethod
    def execute_handover(
        cls,
        conversation: Conversation,
        reason: str,
        ai_state: Optional[AIConversationState] = None,
    ) -> AIConversationState:
        """
        Executes the handover: transitions conversation state to HANDOVER_REQUESTED,
        updates priority, creates notification for team members, and returns updated state.
        """
        if ai_state is None:
            ai_state, _ = AIConversationState.objects.get_or_create(
                conversation=conversation,
                defaults={'business': conversation.business},
            )

        ai_state.trigger_handover(reason)

        # Elevate priority of conversation if urgent
        if "URGENT" in reason or "COMPLAINT" in reason:
            conversation.priority = Conversation.Priority.URGENT
        elif conversation.priority == Conversation.Priority.LOW:
            conversation.priority = Conversation.Priority.HIGH
        conversation.save(update_fields=['priority', 'updated_at'])

        # Notify business owner / assigned agent
        cls._notify_agents(conversation, reason)

        logger.info(
            "Conversation #%d transitioned to HANDOVER_REQUESTED (reason: %s).",
            conversation.pk, reason,
        )
        return ai_state

    @classmethod
    def claim_control(cls, conversation: Conversation, agent_user) -> AIConversationState:
        """Agent explicitly takes over control."""
        ai_state, _ = AIConversationState.objects.get_or_create(
            conversation=conversation,
            defaults={'business': conversation.business},
        )
        ai_state.take_human_control(agent_user)
        conversation.assigned_to = agent_user
        conversation.save(update_fields=['assigned_to', 'updated_at'])
        logger.info("Agent %s claimed human control of conversation #%d.", agent_user.email, conversation.pk)
        return ai_state

    @classmethod
    def return_to_ai(cls, conversation: Conversation) -> AIConversationState:
        """Agent returns conversation to AI assistant control."""
        ai_state, _ = AIConversationState.objects.get_or_create(
            conversation=conversation,
            defaults={'business': conversation.business},
        )
        ai_state.resume_ai_control()
        logger.info("Conversation #%d returned to AI control.", conversation.pk)
        return ai_state

    @staticmethod
    def _notify_agents(conversation: Conversation, reason: str) -> None:
        """Creates notifications for assigned agent or business owner."""
        try:
            from apps.notifications.models import Notification

            recipient = conversation.assigned_to or conversation.business.owner
            if not recipient:
                return

            contact_name = conversation.contact.full_name if conversation.contact else f"User {conversation.pk}"
            title = f"AI Handover Needed: {contact_name}"
            msg = f"Conversation #{conversation.pk} on {conversation.channel_type} requires human attention: {reason}."

            Notification.objects.create(
                business=conversation.business,
                recipient=recipient,
                title=title,
                message=msg,
                notification_type=Notification.Type.ALERT,
                target_url=f"/business/inbox/?conversation={conversation.pk}",
            )
        except Exception as exc:
            logger.warning("Could not create handover notification for conv #%d: %s", conversation.pk, exc)
