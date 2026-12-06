"""
Tests for CampaignSendingService: batch execution, provider dispatch mocking,
error handling, atomic counter updates, CRM activity logging.
"""
from unittest.mock import patch, MagicMock
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.businesses.models import Business
from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignEvent,
    CampaignSuppressionRecord,
    CampaignSettings,
)
from apps.campaigns.services.sending_service import CampaignSendingService
from apps.crm.models import Customer, CRMActivity
from apps.unified_inbox.models import Conversation, Message

User = get_user_model()


class CampaignSendingServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='sender@example.com',
            password='password123',
        )
        self.business = Business.objects.create(
            name='Dispatch Corp',
            owner=self.user,
        )
        self.conn = ChannelConnection.objects.create(
            business=self.business,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=ChannelConnection.Status.CONNECTED,
            display_name='WhatsApp Main',
            external_phone_number_id='12345678',
        )
        self.contact = Contact.objects.create(
            business=self.business,
            full_name='Target Customer',
            phone_number='+15553334444',
        )
        self.customer = Customer.objects.create(
            business=self.business,
            contact=self.contact,
            full_name='Target Customer',
            phone_number='+15553334444',
            category='VIP',
        )
        self.conversation = Conversation.objects.create(
            business=self.business,
            channel_connection=self.conn,
            contact=self.contact,
            channel_type='WHATSAPP',
            external_conversation_id='+15553334444',
        )
        # Active 24h inbound window so free-form WhatsApp text is policy-eligible
        Message.objects.create(
            business=self.business,
            conversation=self.conversation,
            sender_type=Message.SenderType.CONTACT,
            sender_contact=self.contact,
            direction=Message.Direction.INBOUND,
            text_content='Hi, send me updates!',
        )
        self.campaign = Campaign.objects.create(
            business=self.business,
            name='Outbound Promo',
            channel_type='WHATSAPP',
            channel_connection=self.conn,
            message_body='Flash sale 50% off!',
            status=Campaign.Status.SCHEDULED,
            created_by=self.user,
        )
        self.recipient = CampaignRecipient.objects.create(
            business=self.business,
            campaign=self.campaign,
            customer=self.customer,
            contact=self.contact,
            channel_type='WHATSAPP',
            destination='+15553334444',
            status=CampaignRecipient.Status.PENDING,
            rendered_content='Flash sale 50% off for Target Customer!',
        )

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_text_message')
    def test_execute_campaign_success(self, mock_send):
        def fake_send(conversation, text, sender_user):
            return Message.objects.create(
                conversation=conversation,
                business=conversation.business,
                sender_type=Message.SenderType.TEAM_MEMBER,
                direction=Message.Direction.OUTBOUND,
                external_message_id='wamid.12345',
                raw_payload={},
            )
        mock_send.side_effect = fake_send

        result = CampaignSendingService.execute_campaign(self.campaign.id)

        self.assertEqual(result['status'], 'finished')
        self.assertEqual(result['sent'], 1)
        self.assertEqual(result['failed'], 0)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, CampaignRecipient.Status.SENT)

        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, Campaign.Status.COMPLETED)
        self.assertEqual(self.campaign.sent_count, 1)

        # Check CRM Activity was logged
        activity = CRMActivity.objects.filter(
            business=self.business,
            customer=self.customer,
            activity_type=CRMActivity.ActivityType.OTHER,
        ).first()
        self.assertIsNotNone(activity)

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_text_message')
    def test_execute_campaign_failure(self, mock_send):
        self.recipient.max_retries = 1
        self.recipient.save()
        mock_send.side_effect = Exception("Meta API rate limit exceeded")

        result = CampaignSendingService.execute_campaign(self.campaign.id)

        self.assertEqual(result['status'], 'finished')
        self.assertEqual(result['sent'], 0)
        self.assertEqual(result['failed'], 1)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, CampaignRecipient.Status.FAILED)
        self.assertIn("Meta API rate limit exceeded", self.recipient.error_message)

        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.failed_count, 1)

    def test_suppressed_recipient_skipped_during_execution(self):
        CampaignSuppressionRecord.objects.create(
            business=self.business,
            destination='+15553334444',
            channel_type='WHATSAPP',
            reason=CampaignSuppressionRecord.Reason.OPT_OUT,
        )

        result = CampaignSendingService.execute_campaign(self.campaign.id)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, CampaignRecipient.Status.SKIPPED)
        self.assertEqual(self.recipient.exclusion_reason, CampaignRecipient.ExclusionReason.OPTED_OUT)
