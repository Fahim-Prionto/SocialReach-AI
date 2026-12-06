"""
Comprehensive Step 10.1 Integrity, State Machine, Provider Outcome, Compliance,
Channel Policy, Recovery, Webhook, Attachment Security, and Attribution Tests.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.businesses.models import Business, BusinessMembership
from apps.campaigns.models import (
    Campaign,
    CampaignAttachment,
    CampaignConversionRecord,
    CampaignDispatchAttempt,
    CampaignEvent,
    CampaignRecipient,
    CampaignSettings,
    CampaignSuppressionAuditLog,
    CampaignSuppressionRecord,
    CampaignTemplate,
)
from apps.campaigns.services.analytics_service import CampaignAnalyticsService
from apps.campaigns.services.attachment_security import validate_campaign_attachment
from apps.campaigns.services.channel_policy_service import ChannelPolicyService
from apps.campaigns.services.compliance_service import CampaignComplianceService
from apps.campaigns.services.rate_limit_service import CampaignRateLimitService
from apps.campaigns.services.reconciliation_service import CampaignReconciliationService
from apps.campaigns.services.scheduling_service import CampaignSchedulingService
from apps.campaigns.services.sending_service import CampaignSendingService
from apps.campaigns.services.state_machine import (
    CampaignRecipientStateMachine,
    InvalidRecipientTransitionError,
)
from apps.campaigns.tasks import recover_stalled_campaigns_task, sync_campaign_delivery_statuses
from apps.contacts.models import Contact
from apps.crm.models import Customer, Lead, Sale
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message, MessageStatusEvent
from apps.whatsapp.services.client import WhatsAppAPIError, WhatsAppAmbiguousTimeoutError, WhatsAppClient
from apps.whatsapp.services.status_service import WhatsAppStatusService

User = get_user_model()


class Step101IntegrityTestMixin:
    def _setup_tenant(self, name='Tenant A', email='admin_a@example.com'):
        user = User.objects.create_user(email=email, password='password123', role='BUSINESS_ADMIN')
        biz = Business.objects.create(name=name, owner=user, status=Business.Status.APPROVED, is_active=True)
        BusinessMembership.objects.create(
            business=biz, user=user, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE
        )
        conn = ChannelConnection.objects.create(
            business=biz,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=ChannelConnection.Status.CONNECTED,
            display_name='WA Main',
            external_phone_number_id='99887766',
        )
        return user, biz, conn

    def _create_wa_eligible_recipient(self, biz, conn, user, phone='+15551002000', template_name='promo_v1'):
        contact = Contact.objects.create(business=biz, full_name='Jane Doe', phone_number=phone)
        customer = Customer.objects.create(business=biz, contact=contact, full_name='Jane Doe', phone_number=phone)
        conv = Conversation.objects.create(
            business=biz, channel_connection=conn, contact=contact, channel_type='WHATSAPP', external_conversation_id=phone
        )
        Message.objects.create(
            business=biz, conversation=conv, sender_type=Message.SenderType.CONTACT,
            sender_contact=contact, direction=Message.Direction.INBOUND, text_content='Hello!'
        )
        campaign = Campaign.objects.create(
            business=biz, name='Hardened Campaign', channel_type='WHATSAPP', channel_connection=conn,
            message_body='Hi {{first_name}}', whatsapp_template_name=template_name,
            status=Campaign.Status.SCHEDULED, created_by=user,
        )
        recipient = CampaignRecipient.objects.create(
            business=biz, campaign=campaign, customer=customer, contact=contact,
            channel_type='WHATSAPP', destination=phone,
            status=CampaignRecipient.Status.PENDING,
            idempotency_key=f"camp:{campaign.id}:ch:WHATSAPP:dest:{phone}",
        )
        return campaign, recipient, conv, contact, customer


class RecipientStateMachineTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user, self.biz, self.conn = self._setup_tenant()
        self.campaign, self.recipient, _, _, _ = self._create_wa_eligible_recipient(
            self.biz, self.conn, self.user
        )

    def test_valid_state_progression_and_counters(self):
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.PROCESSING)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.SENT)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.DELIVERED)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.READ)

        self.recipient.refresh_from_db()
        self.campaign.refresh_from_db()
        self.assertEqual(self.recipient.status, CampaignRecipient.Status.READ)
        self.assertEqual(self.campaign.sent_count, 1)
        self.assertEqual(self.campaign.delivered_count, 1)
        self.assertEqual(self.campaign.read_count, 1)

    def test_invalid_backwards_transitions_blocked(self):
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.PROCESSING)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.SENT)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.DELIVERED)
        CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.READ)

        for bad_target in (
            CampaignRecipient.Status.PENDING,
            CampaignRecipient.Status.SENT,
            CampaignRecipient.Status.DELIVERED,
            CampaignRecipient.Status.FAILED,
            CampaignRecipient.Status.CANCELLED,
        ):
            with self.assertRaises(InvalidRecipientTransitionError):
                CampaignRecipientStateMachine.transition(self.recipient.id, bad_target)

    def test_unknown_outcome_cannot_reset_to_pending(self):
        CampaignRecipientStateMachine.transition(
            self.recipient.id,
            CampaignRecipient.Status.PROCESSING,
            update_fields_extra={'dispatch_outcome': CampaignRecipient.DispatchOutcome.UNKNOWN},
        )
        with self.assertRaises(InvalidRecipientTransitionError):
            CampaignRecipientStateMachine.transition(self.recipient.id, CampaignRecipient.Status.PENDING)


class ProviderTimeoutAndOutcomeTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user, self.biz, self.conn = self._setup_tenant()

    @patch('apps.whatsapp.services.client.requests.request')
    def test_whatsapp_client_does_not_retry_post_read_timeout(self, mock_req):
        mock_req.side_effect = requests.ReadTimeout("Read timed out")
        client = WhatsAppClient(access_token='tok', phone_number_id='123')
        with self.assertRaises(WhatsAppAmbiguousTimeoutError):
            client.send_template_message(to='15551002000', template_name='promo_v1', retry_on_timeout=False)
        # Must execute HTTP POST exactly ONCE (no duplicate retry!)
        self.assertEqual(mock_req.call_count, 1)

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_template_message')
    def test_ambiguous_timeout_records_unknown_outcome_and_never_retries(self, mock_send):
        campaign, recipient, _, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        mock_send.side_effect = WhatsAppAmbiguousTimeoutError("Read timeout after POST")

        result = CampaignSendingService.execute_campaign(campaign.id)
        self.assertEqual(result['unknown'], 1)
        self.assertEqual(mock_send.call_count, 1)

        recipient.refresh_from_db()
        self.assertEqual(recipient.status, CampaignRecipient.Status.PROCESSING)
        self.assertEqual(recipient.dispatch_outcome, CampaignRecipient.DispatchOutcome.UNKNOWN)
        self.assertIsNone(recipient.lease_expires_at)

        attempt = CampaignDispatchAttempt.objects.get(recipient=recipient)
        self.assertEqual(attempt.outcome, CampaignRecipient.DispatchOutcome.UNKNOWN)
        self.assertEqual(attempt.retry_decision, CampaignDispatchAttempt.RetryDecision.RECONCILE_REQUIRED)

        # Running execute_campaign again or recovery MUST NOT resend it
        result2 = CampaignSendingService.execute_campaign(campaign.id)
        self.assertEqual(result2['processed'], 0)
        self.assertEqual(mock_send.call_count, 1)

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_template_message')
    def test_retryable_429_schedules_backoff_retry(self, mock_send):
        campaign, recipient, _, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        mock_send.side_effect = WhatsAppAPIError("Rate limit", status_code=429, error_code=130429)

        CampaignSendingService.execute_campaign(campaign.id)
        recipient.refresh_from_db()
        self.assertEqual(recipient.status, CampaignRecipient.Status.PENDING)
        self.assertEqual(recipient.dispatch_outcome, CampaignRecipient.DispatchOutcome.RETRYABLE_FAILURE)
        self.assertIsNotNone(recipient.next_retry_at)
        self.assertGreater(recipient.next_retry_at, timezone.now())

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_template_message')
    def test_terminal_400_does_not_retry(self, mock_send):
        campaign, recipient, _, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        mock_send.side_effect = WhatsAppAPIError("Bad template params", status_code=400, error_code=132000)

        CampaignSendingService.execute_campaign(campaign.id)
        recipient.refresh_from_db()
        self.assertEqual(recipient.status, CampaignRecipient.Status.FAILED)
        self.assertEqual(recipient.dispatch_outcome, CampaignRecipient.DispatchOutcome.REJECTED)
        self.assertEqual(mock_send.call_count, 1)


class ChannelPolicyTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user, self.biz, self.conn = self._setup_tenant()

    def test_whatsapp_without_template_and_no_24h_window_blocked(self):
        contact = Contact.objects.create(business=self.biz, full_name='No Window', phone_number='+15559990001')
        camp = Campaign.objects.create(
            business=self.biz, name='Cold WA', channel_type='WHATSAPP', channel_connection=self.conn,
            message_body='Cold promo', status=Campaign.Status.SENDING, created_by=self.user,
        )
        rec = CampaignRecipient.objects.create(
            business=self.biz, campaign=camp, contact=contact, channel_type='WHATSAPP', destination='+15559990001'
        )
        res = ChannelPolicyService.validate_dispatch(camp, rec)
        self.assertFalse(res.eligible)
        self.assertEqual(res.code, 'REQUIRES_APPROVED_TEMPLATE')

    def test_whatsapp_with_official_template_allowed_without_24h_window(self):
        contact = Contact.objects.create(business=self.biz, full_name='Cold Template', phone_number='+15559990002')
        camp = Campaign.objects.create(
            business=self.biz, name='Template WA', channel_type='WHATSAPP', channel_connection=self.conn,
            message_body='Promo', whatsapp_template_name='winter_sale', status=Campaign.Status.SENDING, created_by=self.user,
        )
        rec = CampaignRecipient.objects.create(
            business=self.biz, campaign=camp, contact=contact, channel_type='WHATSAPP', destination='+15559990002'
        )
        res = ChannelPolicyService.validate_dispatch(camp, rec)
        self.assertTrue(res.eligible)
        self.assertEqual(res.send_mode, 'WHATSAPP_TEMPLATE')

    def test_messenger_24h_window_enforcement(self):
        fb_conn = ChannelConnection.objects.create(
            business=self.biz, channel_type=ChannelConnection.ChannelType.FACEBOOK,
            status=ChannelConnection.Status.CONNECTED, display_name='FB Page', external_account_id='pg_1'
        )
        contact = Contact.objects.create(business=self.biz, full_name='FB User', notes='psid:12345')
        conv = Conversation.objects.create(
            business=self.biz, channel_connection=fb_conn, contact=contact,
            channel_type='FACEBOOK', external_conversation_id='12345'
        )
        camp = Campaign.objects.create(
            business=self.biz, name='FB Camp', channel_type='FACEBOOK', channel_connection=fb_conn,
            message_body='Hey!', status=Campaign.Status.SENDING, created_by=self.user,
        )
        rec = CampaignRecipient.objects.create(
            business=self.biz, campaign=camp, contact=contact, channel_type='FACEBOOK', destination='12345'
        )
        # No inbound message -> blocked
        res = ChannelPolicyService.validate_dispatch(camp, rec, conversation=conv)
        self.assertFalse(res.eligible)
        self.assertEqual(res.code, 'WINDOW_EXPIRED')

        # Add fresh inbound message -> allowed
        Message.objects.create(
            business=self.biz, conversation=conv, sender_type=Message.SenderType.CONTACT,
            sender_contact=contact, direction=Message.Direction.INBOUND, text_content='Hi!'
        )
        res2 = ChannelPolicyService.validate_dispatch(camp, rec, conversation=conv)
        self.assertTrue(res2.eligible)

    def test_instagram_personal_account_blocked(self):
        ig_conn = ChannelConnection.objects.create(
            business=self.biz, channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            status=ChannelConnection.Status.CONNECTED, display_name='IG Personal',
            external_account_id='ig_1', metadata={'account_type': 'PERSONAL'}
        )
        contact = Contact.objects.create(business=self.biz, full_name='IG User', notes='igsid:98765')
        camp = Campaign.objects.create(
            business=self.biz, name='IG Camp', channel_type='INSTAGRAM', channel_connection=ig_conn,
            message_body='Hey!', status=Campaign.Status.SENDING, created_by=self.user,
        )
        rec = CampaignRecipient.objects.create(
            business=self.biz, campaign=camp, contact=contact, channel_type='INSTAGRAM', destination='98765'
        )
        res = ChannelPolicyService.validate_dispatch(camp, rec)
        self.assertFalse(res.eligible)
        self.assertEqual(res.code, 'CHANNEL_UNSUPPORTED')


class ComplianceAndOptOutTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user, self.biz, self.conn = self._setup_tenant()

    def test_opt_out_punctuation_and_false_positive_guard(self):
        self.assertTrue(
            CampaignComplianceService.check_and_process_opt_out(
                self.biz, "STOP!", "+15552223333", "WHATSAPP"
            )
        )
        self.assertTrue(CampaignComplianceService.is_suppressed(self.biz, "+15552223333", "WHATSAPP"))

        # Long conversational question must NOT trigger opt-out false positive
        self.assertFalse(
            CampaignComplianceService.check_and_process_opt_out(
                self.biz,
                "Hi team, could you tell me what time you stop serving lunch on Fridays?",
                "+15552224444",
                "WHATSAPP",
            )
        )
        self.assertFalse(CampaignComplianceService.is_suppressed(self.biz, "+15552224444", "WHATSAPP"))

    def test_fb_inbound_opt_out_extracts_psid_when_external_id_blank(self):
        fb_conn = ChannelConnection.objects.create(
            business=self.biz, channel_type=ChannelConnection.ChannelType.FACEBOOK,
            status=ChannelConnection.Status.CONNECTED, display_name='FB', external_account_id='pg_2'
        )
        contact = Contact.objects.create(business=self.biz, full_name='FB Opt', notes='psid:55667788')
        conv = Conversation.objects.create(
            business=self.biz, channel_connection=fb_conn, contact=contact,
            channel_type='FACEBOOK', external_conversation_id=''
        )
        Message.objects.create(
            business=self.biz, conversation=conv, sender_type=Message.SenderType.CONTACT,
            sender_contact=contact, direction=Message.Direction.INBOUND, text_content='Unsubscribe'
        )
        self.assertTrue(CampaignComplianceService.is_suppressed(self.biz, '55667788', 'FACEBOOK'))

    def test_revoke_suppression_preserves_record_and_creates_audit_log(self):
        rec = CampaignComplianceService.suppress_recipient(
            self.biz, '+15558889999', 'WHATSAPP', opt_out_text='STOP', actor=self.user
        )
        CampaignComplianceService.revoke_suppression(rec, actor=self.user, reason='Customer re-consented via portal')
        rec.refresh_from_db()
        self.assertFalse(rec.is_active)
        self.assertEqual(rec.revoked_by, self.user)
        self.assertEqual(CampaignSuppressionAuditLog.objects.filter(suppression_record=rec).count(), 2)


class RecoveryReconciliationAndWebhookTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user, self.biz, self.conn = self._setup_tenant()

    def test_stale_lease_recovery_vs_unknown_outcome_preservation(self):
        camp, rec1, _, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user, phone='+15551110001')
        camp.status = Campaign.Status.SENDING
        camp.save()
        rec2 = CampaignRecipient.objects.create(
            business=self.biz, campaign=camp, channel_type='WHATSAPP', destination='+15551110002',
            status=CampaignRecipient.Status.PROCESSING,
            dispatch_outcome=CampaignRecipient.DispatchOutcome.UNKNOWN,
            lease_expires_at=timezone.now() - timedelta(minutes=10),
        )
        rec1.status = CampaignRecipient.Status.PROCESSING
        rec1.lease_expires_at = timezone.now() - timedelta(minutes=10)
        rec1.save()

        report = recover_stalled_campaigns_task()
        rec1.refresh_from_db()
        rec2.refresh_from_db()

        self.assertEqual(rec1.status, CampaignRecipient.Status.PENDING)
        # UNKNOWN outcome must NOT be reset back to PENDING
        self.assertEqual(rec2.status, CampaignRecipient.Status.PROCESSING)
        self.assertGreaterEqual(report['repairs_applied'], 1)

    def test_webhook_deduplication_and_out_of_order_protection(self):
        camp, rec, conv, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        msg = Message.objects.create(
            business=self.biz, conversation=conv, sender_type=Message.SenderType.TEAM_MEMBER,
            direction=Message.Direction.OUTBOUND, external_message_id='wamid.order_001',
            delivery_status=Message.DeliveryStatus.SENT,
        )
        CampaignRecipientStateMachine.transition(rec.id, CampaignRecipient.Status.PROCESSING)
        CampaignRecipientStateMachine.transition(
            rec.id, CampaignRecipient.Status.SENT, update_fields_extra={'message': msg, 'provider_message_id': 'wamid.order_001'}
        )

        # Read arrives first
        WhatsAppStatusService.process_status_update(
            {'id': 'wamid.order_001', 'status': 'read', 'timestamp': '1700000200'}, self.conn
        )
        # Duplicate Read arrives -> ignored
        WhatsAppStatusService.process_status_update(
            {'id': 'wamid.order_001', 'status': 'read', 'timestamp': '1700000200'}, self.conn
        )
        # Older Delivered arrives out of order -> must NOT downgrade READ!
        WhatsAppStatusService.process_status_update(
            {'id': 'wamid.order_001', 'status': 'delivered', 'timestamp': '1700000100'}, self.conn
        )

        rec.refresh_from_db()
        camp.refresh_from_db()
        msg.refresh_from_db()
        self.assertEqual(rec.status, CampaignRecipient.Status.READ)
        self.assertEqual(msg.delivery_status, Message.DeliveryStatus.READ)
        self.assertEqual(camp.delivered_count, 1)
        self.assertEqual(camp.read_count, 1)
        self.assertEqual(MessageStatusEvent.objects.filter(message=msg).count(), 2)

    def test_conversion_attribution_idempotency(self):
        camp, rec, _, _, customer = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        CampaignRecipientStateMachine.transition(rec.id, CampaignRecipient.Status.PROCESSING)
        CampaignRecipientStateMachine.transition(
            rec.id, CampaignRecipient.Status.SENT, update_fields_extra={'sent_at': timezone.now()}
        )

        with self.captureOnCommitCallbacks(execute=True):
            sale = Sale.objects.create(
                business=self.biz, sale_number='SAL-9001', customer=customer,
                total_amount=Decimal('150.00'), status=Sale.Status.COMPLETED
            )
            # Duplicate attribution attempt for same sale -> idempotent no-op
            CampaignAnalyticsService.attribute_conversion(self.biz, customer=customer, sale=sale, amount=Decimal('150.00'))

        camp.refresh_from_db()
        self.assertEqual(CampaignConversionRecord.objects.filter(campaign=camp, sale=sale).count(), 1)
        self.assertEqual(camp.conversion_count, 1)
        self.assertEqual(camp.total_revenue, Decimal('150.00'))

    def test_rate_limiter_postgresql_fallback_enforces_limit(self):
        settings_obj, _ = CampaignSettings.objects.get_or_create(business=self.biz)
        settings_obj.rate_limit_per_minute = 2
        settings_obj.save()

        camp, rec, _, _, _ = self._create_wa_eligible_recipient(self.biz, self.conn, self.user)
        for i in range(2):
            CampaignDispatchAttempt.objects.create(
                business=self.biz, campaign=camp, recipient=rec, channel_type='WHATSAPP',
                attempt_number=i + 1, attempt_identifier=f'rl_att_{i}_{camp.id}'
            )

        with patch('apps.campaigns.services.rate_limit_service.CampaignRateLimitService._try_redis_slot', return_value=None):
            allowed, _ = CampaignRateLimitService.acquire_slot(self.biz, self.conn)
        self.assertFalse(allowed)


class SecurityAndAttachmentTests(Step101IntegrityTestMixin, TestCase):
    def setUp(self):
        self.user_a, self.biz_a, self.conn_a = self._setup_tenant('Biz A', 'a@example.com')
        self.user_b, self.biz_b, self.conn_b = self._setup_tenant('Biz B', 'b@example.com')

        self.readonly_user = User.objects.create_user(email='ro@example.com', password='pw', role='TEAM_MEMBER')
        BusinessMembership.objects.create(
            business=self.biz_a, user=self.readonly_user,
            role=BusinessMembership.Role.READ_ONLY, status=BusinessMembership.Status.ACTIVE
        )

    def test_attachment_validation_blocks_executables_and_mime_spoofing(self):
        exe_file = SimpleUploadedFile('malware.pdf', b'MZ\x90\x00executable', content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_campaign_attachment(exe_file, channel_type='WHATSAPP')

        svg_file = SimpleUploadedFile('xss.png', b'<svg onload=alert(1)>', content_type='image/png')
        with self.assertRaises(ValidationError):
            validate_campaign_attachment(svg_file, channel_type='WHATSAPP')

        # Instagram does not support PDF documents
        valid_pdf = SimpleUploadedFile('brochure.pdf', b'%PDF-1.4\n...', content_type='application/pdf')
        validate_campaign_attachment(valid_pdf, channel_type='WHATSAPP')
        with self.assertRaises(ValidationError):
            validate_campaign_attachment(valid_pdf, channel_type='INSTAGRAM')

    def test_cross_tenant_attachment_download_blocked(self):
        camp_a = Campaign.objects.create(
            business=self.biz_a, name='Att Camp', channel_type='WHATSAPP', channel_connection=self.conn_a,
            message_body='Hi', created_by=self.user_a
        )
        pdf = SimpleUploadedFile('guide.pdf', b'%PDF-1.4\nhello', content_type='application/pdf')
        att = CampaignAttachment.objects.create(
            business=self.biz_a, campaign=camp_a, file=pdf, filename='guide.pdf',
            file_size=pdf.size, content_type='application/pdf', uploaded_by=self.user_a
        )

        client = Client()
        client.force_login(self.user_b)
        sess = client.session
        sess['current_business_id'] = self.biz_b.id
        sess.save()

        resp_b = client.get(reverse('campaign_attachment_download', args=[camp_a.id, att.id]))
        self.assertEqual(resp_b.status_code, 404)

        client.force_login(self.user_a)
        sess = client.session
        sess['current_business_id'] = self.biz_a.id
        sess.save()
        resp_a = client.get(reverse('campaign_attachment_download', args=[camp_a.id, att.id]))
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(resp_a['X-Content-Type-Options'], 'nosniff')

    def test_readonly_role_blocked_from_campaign_mutations(self):
        camp_a = Campaign.objects.create(
            business=self.biz_a, name='RBAC Camp', channel_type='WHATSAPP', channel_connection=self.conn_a,
            message_body='Hi', status=Campaign.Status.SENDING, created_by=self.user_a
        )
        client = Client()
        client.force_login(self.readonly_user)
        sess = client.session
        sess['current_business_id'] = self.biz_a.id
        sess.save()

        self.assertEqual(client.post(reverse('campaign_pause', args=[camp_a.id])).status_code, 403)
        self.assertEqual(client.post(reverse('campaign_delete', args=[camp_a.id])).status_code, 403)
        self.assertEqual(client.post(reverse('campaign_api_ai_generate')).status_code, 403)

    def test_cancellation_preserves_in_flight_and_sent_recipients(self):
        camp, r_pending, _, _, _ = self._create_wa_eligible_recipient(self.biz_a, self.conn_a, self.user_a, phone='+15551110010')
        r_sent = CampaignRecipient.objects.create(
            business=self.biz_a, campaign=camp, channel_type='WHATSAPP', destination='+15551110011',
            status=CampaignRecipient.Status.SENT, provider_message_id='wamid.keep'
        )
        r_inflight = CampaignRecipient.objects.create(
            business=self.biz_a, campaign=camp, channel_type='WHATSAPP', destination='+15551110012',
            status=CampaignRecipient.Status.PROCESSING
        )

        CampaignSchedulingService.cancel_campaign(camp, self.user_a, reason='Emergency halt')
        camp.refresh_from_db()
        r_pending.refresh_from_db()
        r_sent.refresh_from_db()
        r_inflight.refresh_from_db()

        self.assertEqual(camp.status, Campaign.Status.CANCELLED)
        self.assertEqual(camp.cancelled_by, self.user_a)
        self.assertEqual(camp.cancellation_reason, 'Emergency halt')
        self.assertEqual(r_pending.status, CampaignRecipient.Status.CANCELLED)
        self.assertEqual(r_sent.status, CampaignRecipient.Status.SENT)
        self.assertEqual(r_inflight.status, CampaignRecipient.Status.PROCESSING)
