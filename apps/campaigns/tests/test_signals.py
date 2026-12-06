"""
Tests for campaign signals: inbound message opt-out interception, reply attribution, and lifecycle automation event dispatch.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.businesses.models import Business
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignSuppressionRecord,
    CampaignEvent,
)
from apps.contacts.models import Contact
from apps.unified_inbox.models import Conversation, Message

User = get_user_model()


class CampaignSignalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='signaluser@example.com',
            password='password123',
        )
        self.business = Business.objects.create(
            name='Signal Corp',
            owner=self.user,
        )
        self.contact = Contact.objects.create(
            business=self.business,
            full_name='Signal Contact',
            phone_number='+15556667777',
        )
        self.conversation = Conversation.objects.create(
            business=self.business,
            contact=self.contact,
            channel_type='WHATSAPP',
            external_conversation_id='+15556667777',
        )
        self.campaign = Campaign.objects.create(
            business=self.business,
            name='Signal Campaign',
            channel_type='WHATSAPP',
            status=Campaign.Status.SENDING,
        )

    @patch('apps.campaigns.signals._dispatch_campaign_event')
    def test_inbound_opt_out_signal(self, mock_dispatch):
        with self.captureOnCommitCallbacks(execute=True):
            Message.objects.create(
                conversation=self.conversation,
                sender_type='CUSTOMER',
                direction=Message.Direction.INBOUND,
                text_content='STOP',
                business=self.business,
            )

        self.assertTrue(
            CampaignSuppressionRecord.objects.filter(
                business=self.business,
                destination='+15556667777',
                is_active=True,
            ).exists()
        )
        mock_dispatch.assert_called_with(
            self.business.id,
            'CAMPAIGN_OPT_OUT',
            {'destination': '+15556667777', 'text': 'STOP'},
        )

    @patch('apps.campaigns.signals._dispatch_campaign_event')
    def test_inbound_reply_attribution(self, mock_dispatch):
        recipient = CampaignRecipient.objects.create(
            business=self.business,
            campaign=self.campaign,
            contact=self.contact,
            channel_type='WHATSAPP',
            destination='+15556667777',
            status=CampaignRecipient.Status.DELIVERED,
            sent_at=timezone.now() - timedelta(days=1),
        )

        with self.captureOnCommitCallbacks(execute=True):
            msg = Message.objects.create(
                conversation=self.conversation,
                sender_type='CUSTOMER',
                direction=Message.Direction.INBOUND,
                text_content='I am interested in this deal!',
                business=self.business,
            )

        recipient.refresh_from_db()
        self.assertTrue(recipient.has_replied)

        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.replied_count, 1)

        event = CampaignEvent.objects.filter(
            campaign=self.campaign,
            event_type=CampaignEvent.EventType.REPLY,
        ).first()
        self.assertIsNotNone(event)

    @patch('apps.campaigns.signals._dispatch_campaign_event')
    def test_campaign_status_change_dispatches_event(self, mock_dispatch):
        with self.captureOnCommitCallbacks(execute=True):
            self.campaign.status = Campaign.Status.COMPLETED
            self.campaign.save()

        mock_dispatch.assert_called_with(
            self.business.id,
            'CAMPAIGN_COMPLETED',
            {
                'campaign_id': self.campaign.id,
                'name': self.campaign.name,
                'sent': self.campaign.sent_count,
                'delivered': self.campaign.delivered_count,
            },
        )
