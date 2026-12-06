"""
Tests for CampaignSchedulingService: scheduling, approval gate, rejection, pause, resume, cancellation, audit events.
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.businesses.models import Business, BusinessMembership
from apps.integrations.models import ChannelConnection
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignEvent,
    CampaignSettings,
)
from apps.campaigns.services.scheduling_service import CampaignSchedulingService
from apps.crm.models import Customer

User = get_user_model()


class CampaignSchedulingServiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email='owner@example.com',
            password='password123',
        )
        self.agent = User.objects.create_user(
            email='agent@example.com',
            password='password123',
        )
        self.business = Business.objects.create(
            name='Scheduling Corp',
            owner=self.owner,
        )
        BusinessMembership.objects.create(
            business=self.business,
            user=self.owner,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
        )
        BusinessMembership.objects.create(
            business=self.business,
            user=self.agent,
            role=BusinessMembership.Role.SALES_AGENT,
        )

        self.conn = ChannelConnection.objects.create(
            business=self.business,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=ChannelConnection.Status.CONNECTED,
            display_name='WhatsApp Main',
            external_phone_number_id='12345678',
        )

        # Create 1 customer
        Customer.objects.create(
            business=self.business,
            full_name='Target Customer',
            phone_number='+15551112222',
            category='VIP',
        )

        self.campaign = Campaign.objects.create(
            business=self.business,
            name='Black Friday Broadcast',
            channel_type='WHATSAPP',
            channel_connection=self.conn,
            message_body='Huge sales today!',
            audience_criteria={'customer_categories': ['VIP']},
            status=Campaign.Status.DRAFT,
        )

    @patch('apps.campaigns.services.scheduling_service.CampaignSchedulingService._dispatch_campaign_task')
    def test_schedule_campaign_immediate(self, mock_dispatch):
        now = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            scheduled = CampaignSchedulingService.schedule_campaign(
                campaign=self.campaign,
                scheduled_at=now,
                user=self.owner,
            )
        self.assertEqual(scheduled.status, Campaign.Status.SCHEDULED)
        mock_dispatch.assert_called_once_with(self.campaign.id)

        # Audit event created
        event = CampaignEvent.objects.filter(campaign=self.campaign, event_type=CampaignEvent.EventType.SCHEDULED).first()
        self.assertIsNotNone(event)

    def test_schedule_requires_active_connection(self):
        self.conn.status = ChannelConnection.Status.DISCONNECTED
        self.conn.save()

        with self.assertRaises(ValueError):
            CampaignSchedulingService.schedule_campaign(
                campaign=self.campaign,
                scheduled_at=timezone.now(),
                user=self.owner,
            )

    def test_schedule_requires_quota(self):
        settings, _ = CampaignSettings.objects.get_or_create(business=self.business)
        settings.monthly_message_quota = 1
        settings.messages_sent_this_month = 1
        settings.save()

        with self.assertRaises(ValueError):
            CampaignSchedulingService.schedule_campaign(
                campaign=self.campaign,
                scheduled_at=timezone.now(),
                user=self.owner,
            )

    def test_approval_workflow_gating(self):
        settings, _ = CampaignSettings.objects.get_or_create(business=self.business)
        settings.require_approval = True
        settings.save()

        # Non-admin schedules campaign
        scheduled = CampaignSchedulingService.schedule_campaign(
            campaign=self.campaign,
            scheduled_at=timezone.now(),
            user=self.agent,
        )
        self.assertEqual(scheduled.status, Campaign.Status.PENDING_APPROVAL)

        # Admin approves
        with patch('apps.campaigns.services.scheduling_service.CampaignSchedulingService._dispatch_campaign_task') as mock_dispatch:
            with self.captureOnCommitCallbacks(execute=True):
                approved = CampaignSchedulingService.approve_campaign(scheduled, user=self.owner)
            self.assertEqual(approved.status, Campaign.Status.SCHEDULED)
            self.assertEqual(approved.approved_by, self.owner)
            mock_dispatch.assert_called_once()

    def test_reject_campaign(self):
        self.campaign.status = Campaign.Status.PENDING_APPROVAL
        self.campaign.save()

        rejected = CampaignSchedulingService.reject_campaign(
            campaign=self.campaign,
            user=self.owner,
            reason='Violates discount policy',
        )
        self.assertEqual(rejected.status, Campaign.Status.DRAFT)
        self.assertEqual(rejected.rejection_reason, 'Violates discount policy')

    def test_pause_and_resume(self):
        self.campaign.status = Campaign.Status.SENDING
        self.campaign.save()

        paused = CampaignSchedulingService.pause_campaign(self.campaign, user=self.owner)
        self.assertEqual(paused.status, Campaign.Status.PAUSED)

        with patch('apps.campaigns.services.scheduling_service.CampaignSchedulingService._dispatch_campaign_task') as mock_dispatch:
            with self.captureOnCommitCallbacks(execute=True):
                resumed = CampaignSchedulingService.resume_campaign(paused, user=self.owner)
            self.assertEqual(resumed.status, Campaign.Status.SENDING)
            mock_dispatch.assert_called_once()

    def test_cancel_campaign(self):
        self.campaign.status = Campaign.Status.SCHEDULED
        self.campaign.save()

        CampaignRecipient.objects.create(
            business=self.business,
            campaign=self.campaign,
            channel_type='WHATSAPP',
            destination='+15551112222',
            status=CampaignRecipient.Status.PENDING,
        )

        cancelled = CampaignSchedulingService.cancel_campaign(self.campaign, user=self.owner, reason='Budget cut')
        self.assertEqual(cancelled.status, Campaign.Status.CANCELLED)

        recipient = CampaignRecipient.objects.get(campaign=self.campaign)
        self.assertEqual(recipient.status, CampaignRecipient.Status.CANCELLED)
