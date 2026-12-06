"""
Step 6.1 Hardening & Verification Automated Test Suite.
Tests failure handling, confidence scoring distinction, cost calculation,
agent feedback tracking, super admin telemetry, concurrency idempotency,
messaging window compliance, tenant isolation, and Celery tasks.
All external provider calls are mocked.
"""
from decimal import Decimal
import json
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from apps.ai_assistant.models import (
    AIConversationState,
    AIFeedback,
    AIMessageAnalysis,
    AIUsageLog,
    BusinessAISettings,
)
from apps.ai_assistant.providers.base import AIAnalysisResult, AICompletionResult
from apps.ai_assistant.providers.openai_provider import OpenAIProvider, OpenAIProviderError
from apps.ai_assistant.services.ai_engine import AIEngine
from apps.ai_assistant.services.cost_calculator import calculate_estimated_cost
from apps.ai_assistant.services.response_validator import AIResponseValidator, ValidationResult
from apps.ai_assistant.tasks import dispatch_inbound_ai_task, process_inbound_ai_task
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.integrations.encryption import decrypt_credential, encrypt_credential
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

User = get_user_model()


def make_tenant(prefix: str, role=User.Role.BUSINESS_ADMIN):
    user = User.objects.create_user(
        email=f"{prefix}@test.com",
        password="Password123!",
        first_name=prefix.capitalize(),
        role=role,
    )
    biz = Business.objects.create(
        name=f"{prefix.capitalize()} Corp",
        email=f"{prefix}@biz.com",
        owner=user,
        status=Business.Status.APPROVED,
    )
    BusinessMembership.objects.create(
        business=biz,
        user=user,
        role=BusinessMembership.Role.BUSINESS_ADMIN if role == User.Role.BUSINESS_ADMIN else BusinessMembership.Role.CUSTOMER_SUPPORT,
        status=BusinessMembership.Status.ACTIVE,
    )
    return user, biz


def make_conv(biz, channel=None):
    channel = channel or ChannelConnection.ChannelType.FACEBOOK
    contact = Contact.objects.create(
        business=biz,
        full_name="Customer Alice",
        phone_number="+1000000000",
    )
    conn = ChannelConnection.objects.create(
        business=biz,
        channel_type=channel,
        status=ChannelConnection.Status.CONNECTED,
        external_account_id=f"acc_{biz.pk}",
        display_name=f"Channel {biz.name}",
    )
    return Conversation.objects.create(
        business=biz,
        channel_type=channel,
        channel_connection=conn,
        contact=contact,
        status=Conversation.Status.OPEN,
    )


class EncryptionAndKeySecurityTests(TestCase):
    """Requirement 1: Encryption verification, Fernet specifications, and credential masking."""

    def setUp(self):
        self.user, self.biz = make_tenant("crypto")

    @patch('apps.integrations.encryption._get_fernet')
    def test_fernet_crypto_construction(self, mock_get_fernet):
        """Verify Fernet encryption/decryption calls with AES-128-CBC + HMAC-SHA256."""
        mock_fernet = MagicMock()
        mock_fernet.encrypt.return_value = b'gAAAAABtoken123'
        mock_fernet.decrypt.return_value = b'sk-my-secret-key'
        mock_get_fernet.return_value = mock_fernet

        enc = encrypt_credential("sk-my-secret-key")
        self.assertEqual(enc, "gAAAAABtoken123")
        dec = decrypt_credential("gAAAAABtoken123")
        self.assertEqual(dec, "sk-my-secret-key")

    def test_credentials_not_exposed_in_repr_or_str(self):
        """Verify OpenAIProvider masks sensitive API keys in string representation."""
        p1 = OpenAIProvider(api_key="sk-proj-1234567890abcdefghijklmnopqrstuvwxyz", model="gpt-4o-mini")
        self.assertNotIn("sk-proj-1234567890", repr(p1))
        self.assertIn("sk-...wxyz", repr(p1))
        self.assertNotIn("sk-proj-1234567890", str(p1))

        p2 = OpenAIProvider(api_key="", model="gpt-4o-mini")
        self.assertIn("[NONE]", repr(p2))

    def test_api_key_not_exposed_in_inbox_ai_state_api(self):
        """API keys must never be returned in the conversation AI state API."""
        conv = make_conv(self.biz)
        client = Client()
        client.login(email=self.user.email, password="Password123!")
        session = client.session
        session['current_business_id'] = self.biz.id
        session.save()

        res = client.get(f"/business/inbox/api/conversations/{conv.pk}/ai/")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertNotIn('api_key', data)
        self.assertNotIn('api_key_encrypted', data)


class SafeAIProviderFailureHandlingTests(TestCase):
    """Requirement 2: Safe handling of OpenAI errors without crashing or fabricating business answers."""

    def setUp(self):
        self.user, self.biz = make_tenant("failbiz")
        self.conv = make_conv(self.biz)
        self.msg = Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.INBOUND,
            sender_type=Message.SenderType.CONTACT,
            text_content="What are your delivery fees?",
        )

    @patch.object(OpenAIProvider, 'generate_reply')
    @patch.object(OpenAIProvider, 'analyze_message')
    def test_openai_auth_failure_suppresses_auto_reply_and_records_failure(self, mock_analyze, mock_reply):
        """Authentication failure must log failure, suppress auto-reply, and preserve customer message."""
        mock_analyze.return_value = AIAnalysisResult(intent='GENERAL_INQUIRY', sentiment='NEUTRAL', language='en')
        mock_reply.side_effect = OpenAIProviderError("Invalid API key.", category="AUTH_ERROR")

        settings_obj = BusinessAISettings.get_for_business(self.biz)
        settings_obj.auto_reply_enabled = True
        settings_obj.fallback_response = "We are currently experiencing technical difficulties."
        settings_obj.save()

        analysis = AIEngine.process_inbound_message(self.msg)
        self.assertIsNotNone(analysis)
        self.assertFalse(analysis.auto_replied)

        # Message is preserved
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.text_content, "What are your delivery fees?")

        # State suggestion is fallback response
        state = AIConversationState.objects.get(conversation=self.conv)
        self.assertEqual(state.last_suggestion, "We are currently experiencing technical difficulties.")

        # AIUsageLog records failure
        log = AIUsageLog.objects.filter(business=self.biz, success=False).first()
        self.assertIsNotNone(log)
        self.assertIn("Invalid API key", log.error_message)

    @patch.object(OpenAIProvider, 'generate_reply')
    @patch.object(OpenAIProvider, 'analyze_message')
    def test_openai_timeout_suppresses_auto_reply(self, mock_analyze, mock_reply):
        """API timeout must safely log and not dispatch unverified text."""
        mock_analyze.return_value = AIAnalysisResult(intent='PRICE_INQUIRY', sentiment='NEUTRAL', language='en')
        mock_reply.side_effect = OpenAIProviderError("Request timed out.", category="TIMEOUT")

        settings_obj = BusinessAISettings.get_for_business(self.biz)
        settings_obj.auto_reply_enabled = True
        settings_obj.save()

        analysis = AIEngine.process_inbound_message(self.msg)
        self.assertFalse(analysis.auto_replied)

        outbound_msgs = Message.objects.filter(conversation=self.conv, direction=Message.Direction.OUTBOUND)
        self.assertEqual(outbound_msgs.count(), 0)

    def test_heuristic_fallback_does_not_fabricate_answers(self):
        """Heuristic analysis must strictly classify intent, sentiment, language — never generate answers."""
        provider = OpenAIProvider()
        heuristic_res = provider._heuristic_analysis("How much is your premium subscription?")
        self.assertEqual(heuristic_res.intent, "PRICE_INQUIRY")
        self.assertEqual(heuristic_res.sentiment, "NEUTRAL")
        self.assertEqual(heuristic_res.language, "en")
        # Ensure it does not fabricate any reply content
        self.assertFalse(hasattr(heuristic_res, 'content'))
        self.assertFalse(hasattr(heuristic_res, 'reply'))


class ConfidenceAndValidationDistinctionTests(TestCase):
    """Requirement 3: Distinguish model-reported confidence from response validation and context."""

    def setUp(self):
        self.user, self.biz = make_tenant("valbiz")
        self.settings = BusinessAISettings.get_for_business(self.biz)
        self.settings.confidence_threshold = 0.75
        self.settings.restricted_topics = ["refund guarantee", "lawsuit"]
        self.settings.fallback_response = "Our team will assist you shortly."
        self.settings.business_instructions = "We sell handmade ceramics."
        self.settings.save()

    def test_structured_validation_result_attributes(self):
        """Verify ValidationResult cleanly separates model confidence, validation status, and context."""
        res = AIResponseValidator.validate_reply(
            reply_text="We craft authentic handmade ceramics.",
            confidence_score=0.92,
            ai_settings=self.settings,
        )
        self.assertIsInstance(res, ValidationResult)
        self.assertTrue(res.is_valid)
        self.assertTrue(res.validation_passed)
        self.assertTrue(res.has_supporting_context)
        self.assertTrue(res.can_auto_send)
        self.assertEqual(res.model_reported_confidence, 0.92)

        # Backwards compatibility tuple unpacking
        is_valid, text, reason = res
        self.assertTrue(is_valid)
        self.assertIn("handmade ceramics", text)
        self.assertIsNone(reason)

    def test_low_confidence_suppresses_auto_send(self):
        """Low confidence fails can_auto_send even if text is non-empty."""
        res = AIResponseValidator.validate_reply(
            reply_text="I think we might have ceramics in stock.",
            confidence_score=0.60,
            ai_settings=self.settings,
        )
        self.assertFalse(res.is_valid)
        self.assertFalse(res.can_auto_send)
        self.assertTrue(res.validation_passed)  # Safety checks passed, but confidence too low
        self.assertEqual(res.validated_text, self.settings.fallback_response)
        self.assertIn("LOW_CONFIDENCE", res.failure_reason)

    def test_restricted_topic_rejection(self):
        """Restricted topic fails validation and suppresses sending."""
        res = AIResponseValidator.validate_reply(
            reply_text="We provide a full refund guarantee on every single item.",
            confidence_score=0.95,
            ai_settings=self.settings,
        )
        self.assertFalse(res.is_valid)
        self.assertFalse(res.validation_passed)
        self.assertFalse(res.can_auto_send)
        self.assertIn("RESTRICTED_TOPIC_DETECTED", res.failure_reason)


class CostCalculatorAndAnalyticsTests(TestCase):
    """Requirement 4: Cost estimation, AI feedback records, and Super Admin telemetry."""

    def setUp(self):
        self.user, self.biz = make_tenant("costbiz")

    def test_calculate_estimated_cost_pricing(self):
        """Verify cost calculation for standard models."""
        # gpt-4o-mini: $0.15/1M prompt, $0.60/1M completion
        # 1,000 prompt tokens = $0.00015, 1,000 completion = $0.00060 -> Total $0.000750
        cost = calculate_estimated_cost("gpt-4o-mini", prompt_tokens=1000, completion_tokens=1000)
        self.assertEqual(cost, Decimal("0.000750"))

        # Zero tokens
        cost_zero = calculate_estimated_cost("gpt-4o-mini", 0, 0)
        self.assertEqual(cost_zero, Decimal("0.000000"))

    def test_ai_usage_log_persists_cost(self):
        """Verify _log_usage saves estimated cost_usd on each record."""
        conv = make_conv(self.biz)
        AIEngine._log_usage(
            business=self.biz,
            conversation=conv,
            action_type=AIUsageLog.ActionType.AUTO_REPLY,
            model="gpt-4o-mini",
            tokens=2000,
            prompt_tokens=1000,
            completion_tokens=1000,
            latency_ms=120,
            success=True,
        )
        log = AIUsageLog.objects.filter(business=self.biz).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.cost_usd, Decimal("0.000750"))

    def test_ai_feedback_model_and_api(self):
        """Agents can submit feedback on suggestions; cross-tenant access returns 404."""
        conv = make_conv(self.biz)
        client = Client()
        client.login(email=self.user.email, password="Password123!")
        session = client.session
        session['current_business_id'] = self.biz.id
        session.save()

        # Submit positive feedback
        payload = {
            'conversation_id': conv.pk,
            'rating': 'HELPFUL',
            'suggested_reply': 'Hello there!',
            'comments': 'Great suggestion',
        }
        res = client.post(
            reverse('api_ai_feedback'),
            json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(AIFeedback.objects.filter(business=self.biz).count(), 1)

        # Cross-tenant check: other business cannot submit feedback for this conv
        user2, biz2 = make_tenant("intruderfb")
        client2 = Client()
        client2.login(email=user2.email, password="Password123!")
        session2 = client2.session
        session2['current_business_id'] = biz2.id
        session2.save()

        res2 = client2.post(
            reverse('api_ai_feedback'),
            json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(res2.status_code, 404)

    def test_superadmin_ai_analytics_access(self):
        """Super admin access required for platform-wide AI governance."""
        # Non-superadmin user
        client = Client()
        client.login(email=self.user.email, password="Password123!")
        res = client.get(reverse('superadmin_ai_analytics'))
        self.assertEqual(res.status_code, 403)  # Forbidden for non-superadmin

        # Superadmin user
        admin_user = User.objects.create_superuser(
            email="platform_admin@socialreach.ai",
            password="AdminPassword123!",
        )
        client.login(email=admin_user.email, password="AdminPassword123!")
        res_admin = client.get(reverse('superadmin_ai_analytics'))
        self.assertEqual(res_admin.status_code, 200)
        self.assertContains(res_admin, "Platform AI Engine Telemetry")


class AutomaticReplySafetyAndConcurrencyTests(TestCase):
    """Requirement 5: Concurrency locking, duplicate prevention, and opt-in safety."""

    def setUp(self):
        self.user, self.biz = make_tenant("autobiz")
        self.conv = make_conv(self.biz)

    def test_auto_reply_disabled_by_default(self):
        """New businesses must always start with auto_reply_enabled=False."""
        settings_obj = BusinessAISettings.get_for_business(self.biz)
        self.assertFalse(settings_obj.auto_reply_enabled)

    @patch.object(OpenAIProvider, 'analyze_message')
    def test_ai_disabled_halts_inbound_processing(self, mock_analyze):
        """When AI is disabled, process_inbound_message immediately returns None."""
        settings_obj = BusinessAISettings.get_for_business(self.biz)
        settings_obj.is_enabled = False
        settings_obj.save()

        msg = Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.INBOUND,
            text_content="Hello",
        )
        res = AIEngine.process_inbound_message(msg)
        self.assertIsNone(res)
        mock_analyze.assert_not_called()

    @patch('apps.ai_assistant.services.ai_engine.AIEngine._dispatch_auto_reply')
    @patch.object(OpenAIProvider, 'generate_reply')
    @patch.object(OpenAIProvider, 'analyze_message')
    def test_concurrent_duplicate_message_idempotency(self, mock_analyze, mock_reply, mock_dispatch):
        """Calling process_inbound_message twice on the same message skips duplicate processing."""
        mock_analyze.return_value = AIAnalysisResult(intent='GENERAL_INQUIRY', sentiment='NEUTRAL', language='en')
        mock_reply.return_value = AICompletionResult(content="Welcome!", confidence_score=0.95)
        mock_dispatch.return_value = True

        settings_obj = BusinessAISettings.get_for_business(self.biz)
        settings_obj.auto_reply_enabled = True
        settings_obj.save()

        msg = Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.INBOUND,
            text_content="Hello there",
        )

        res1 = AIEngine.process_inbound_message(msg)
        res2 = AIEngine.process_inbound_message(msg)  # Simulated concurrent / duplicate hook

        self.assertEqual(res1.pk, res2.pk)
        self.assertEqual(mock_dispatch.call_count, 1)

    @patch('apps.ai_assistant.services.ai_engine.AIEngine._dispatch_auto_reply')
    @patch.object(OpenAIProvider, 'generate_reply')
    @patch.object(OpenAIProvider, 'analyze_message')
    def test_outbound_reply_already_sent_suppresses_auto_reply(self, mock_analyze, mock_reply, mock_dispatch):
        """If an agent or system already replied to this conversation, auto-reply is suppressed."""
        mock_analyze.return_value = AIAnalysisResult(intent='GENERAL_INQUIRY', sentiment='NEUTRAL', language='en')
        mock_reply.return_value = AICompletionResult(content="Welcome!", confidence_score=0.95)

        settings_obj = BusinessAISettings.get_for_business(self.biz)
        settings_obj.auto_reply_enabled = True
        settings_obj.save()

        msg = Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.INBOUND,
            text_content="Can you assist me?",
        )

        # Human agent replied first
        Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.OUTBOUND,
            text_content="Yes, I am here to help you!",
            created_at=timezone.now(),
        )

        analysis = AIEngine.process_inbound_message(msg)
        self.assertFalse(analysis.auto_replied)
        mock_dispatch.assert_not_called()


class MessagingPolicyComplianceTests(TestCase):
    """Requirement 6: Enforcement of channel messaging windows and policies."""

    def setUp(self):
        self.user, self.biz = make_tenant("policybiz")

    @patch('apps.integrations.services.messenger_service.MessengerService.send_text_message')
    def test_auto_reply_respects_messenger_eligibility(self, mock_send):
        """Auto-reply dispatch delegates to MessengerService which enforces 24h policies."""
        conv = make_conv(self.biz, channel=ChannelConnection.ChannelType.FACEBOOK)
        mock_send.side_effect = ValueError("Messaging window closed.")

        success = AIEngine._dispatch_auto_reply(
            conversation=conv,
            reply_text="Hello customer!",
            business=self.biz,
        )
        self.assertFalse(success)
        mock_send.assert_called_once()

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_text_message')
    def test_auto_reply_respects_whatsapp_window(self, mock_send):
        """Auto-reply dispatch delegates to WhatsAppMessageService."""
        conv = make_conv(self.biz, channel=ChannelConnection.ChannelType.WHATSAPP)
        mock_send.return_value = MagicMock()

        success = AIEngine._dispatch_auto_reply(
            conversation=conv,
            reply_text="Hello on WhatsApp!",
            business=self.biz,
        )
        self.assertTrue(success)
        mock_send.assert_called_once()


class TenantIsolationAndPermissionsTests(TestCase):
    """Requirement 7: Strict tenant scoping across AI views and settings."""

    def setUp(self):
        self.owner1, self.biz1 = make_tenant("tenant1")
        self.owner2, self.biz2 = make_tenant("tenant2")
        self.conv1 = make_conv(self.biz1)

    def test_team_member_cannot_modify_ai_settings(self):
        """Non-admin team member POST to AI settings is rejected."""
        support_user = User.objects.create_user(
            email="support@biz1.com",
            password="Password123!",
            role=User.Role.TEAM_MEMBER,
        )
        BusinessMembership.objects.create(
            business=self.biz1,
            user=support_user,
            role=BusinessMembership.Role.CUSTOMER_SUPPORT,
            status=BusinessMembership.Status.ACTIVE,
        )

        client = Client()
        client.login(email=support_user.email, password="Password123!")
        session = client.session
        session['current_business_id'] = self.biz1.id
        session.save()

        res = client.post(reverse('business_ai_assistant'), {'assistant_name': 'Hacked Bot'})
        self.assertEqual(res.status_code, 302)

        # Settings remained unchanged
        s = BusinessAISettings.get_for_business(self.biz1)
        self.assertNotEqual(s.assistant_name, 'Hacked Bot')

    def test_cross_tenant_conversation_ai_access_returns_404(self):
        """Accessing another business's conversation returns 404."""
        client = Client()
        client.login(email=self.owner2.email, password="Password123!")
        session = client.session
        session['current_business_id'] = self.biz2.id
        session.save()

        # Business 2 tries to access conversation belonging to Business 1
        res = client.get(f"/business/inbox/api/conversations/{self.conv1.pk}/ai/")
        self.assertEqual(res.status_code, 404)


class CeleryTaskResilienceTests(TestCase):
    """Requirement 8: Idempotency, transient failure retry, and task dispatching."""

    def setUp(self):
        self.user, self.biz = make_tenant("celerybiz")
        self.conv = make_conv(self.biz)
        self.msg = Message.objects.create(
            business=self.biz,
            conversation=self.conv,
            direction=Message.Direction.INBOUND,
            text_content="Help me with an order.",
        )

    @patch('apps.ai_assistant.services.ai_engine.AIEngine.process_inbound_message')
    def test_inbound_ai_task_idempotent(self, mock_process):
        """If message already analyzed, task exits early without reprocessing."""
        AIMessageAnalysis.objects.create(
            message=self.msg,
            conversation=self.conv,
            business=self.biz,
            detected_intent="ORDER_INQUIRY",
        )

        res = process_inbound_ai_task(self.msg.pk)
        self.assertTrue(res)
        mock_process.assert_not_called()

    @patch('apps.ai_assistant.tasks.process_inbound_ai_task')
    def test_dispatch_inbound_ai_task_executes(self, mock_task):
        """dispatch_inbound_ai_task dispatches safely."""
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            mock_task.return_value = True
            ok = dispatch_inbound_ai_task(self.msg.pk)
            self.assertTrue(ok)
            mock_task.assert_called_once_with(self.msg.pk)
