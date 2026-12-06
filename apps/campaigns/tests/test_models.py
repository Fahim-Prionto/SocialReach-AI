"""
Tests for apps.campaigns models: Campaign, CampaignSettings, AudienceSegment,
CampaignTemplate, CampaignRecipient, CampaignEvent, CampaignSuppressionRecord.
"""
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone

from apps.businesses.models import Business
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignTemplate,
    AudienceSegment,
    CampaignSettings,
    CampaignEvent,
    CampaignSuppressionRecord,
)

User = get_user_model()


class CampaignModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='testowner@example.com',
            password='password123',
        )
        self.business = Business.objects.create(
            name='Alpha Corp',
            owner=self.user,
        )

    def test_campaign_settings_creation_and_quota(self):
        settings = CampaignSettings.objects.create(
            business=self.business,
            monthly_message_quota=1000,
            messages_sent_this_month=250,
        )
        self.assertEqual(settings.remaining_quota, 750)
        self.assertTrue('STOP' in settings.opt_out_keywords)
        self.assertEqual(str(settings), "CampaignSettings(Alpha Corp)")

    def test_campaign_rate_properties(self):
        campaign = Campaign.objects.create(
            business=self.business,
            name='Spring Promotion',
            campaign_type=Campaign.CampaignType.PROMOTIONAL,
            channel_type='WHATSAPP',
            status=Campaign.Status.SENDING,
            sent_count=100,
            delivered_count=80,
            read_count=40,
            replied_count=10,
            failed_count=5,
            conversion_count=4,
        )
        self.assertEqual(campaign.delivery_rate, Decimal('80.00'))
        self.assertEqual(campaign.read_rate, Decimal('50.00'))
        self.assertEqual(campaign.reply_rate, Decimal('12.50'))
        self.assertEqual(campaign.failure_rate, Decimal('5.00'))
        self.assertEqual(campaign.conversion_rate, Decimal('5.00'))

    def test_campaign_rate_properties_zero_denominator(self):
        campaign = Campaign.objects.create(
            business=self.business,
            name='Empty Campaign',
            channel_type='WHATSAPP',
            status=Campaign.Status.DRAFT,
        )
        self.assertEqual(campaign.delivery_rate, Decimal('0.00'))
        self.assertEqual(campaign.read_rate, Decimal('0.00'))
        self.assertEqual(campaign.reply_rate, Decimal('0.00'))
        self.assertEqual(campaign.failure_rate, Decimal('0.00'))
        self.assertEqual(campaign.conversion_rate, Decimal('0.00'))

    def test_campaign_state_properties(self):
        draft = Campaign.objects.create(
            business=self.business,
            name='Draft Camp',
            channel_type='WHATSAPP',
            status=Campaign.Status.DRAFT,
        )
        self.assertTrue(draft.is_editable)
        self.assertFalse(draft.can_pause)
        self.assertFalse(draft.can_resume)

        sending = Campaign.objects.create(
            business=self.business,
            name='Sending Camp',
            channel_type='WHATSAPP',
            status=Campaign.Status.SENDING,
        )
        self.assertFalse(sending.is_editable)
        self.assertTrue(sending.can_cancel)
        self.assertTrue(sending.can_pause)

        paused = Campaign.objects.create(
            business=self.business,
            name='Paused Camp',
            channel_type='WHATSAPP',
            status=Campaign.Status.PAUSED,
        )
        self.assertTrue(paused.can_resume)
        self.assertTrue(paused.can_cancel)

    def test_audience_segment_creation(self):
        segment = AudienceSegment.objects.create(
            business=self.business,
            name='VIPs Only',
            segment_type=AudienceSegment.SegmentType.CUSTOM,
            filter_conditions={'customer_categories': ['VIP']},
        )
        self.assertIn('VIPs Only', str(segment))

    def test_campaign_template_creation(self):
        tmpl = CampaignTemplate.objects.create(
            business=self.business,
            name='Welcome Promo',
            category=CampaignTemplate.Category.WELCOME,
            channel_type=CampaignTemplate.ChannelType.WHATSAPP,
            content='Hello {{first_name}}, welcome to {{business_name}}!',
        )
        self.assertIn('Welcome Promo', str(tmpl))

    def test_recipient_unique_constraint(self):
        campaign = Campaign.objects.create(
            business=self.business,
            name='Broadcast Test',
            channel_type='WHATSAPP',
        )
        CampaignRecipient.objects.create(
            business=self.business,
            campaign=campaign,
            channel_type='WHATSAPP',
            destination='+1234567890',
        )
        with self.assertRaises(IntegrityError):
            CampaignRecipient.objects.create(
                business=self.business,
                campaign=campaign,
                channel_type='WHATSAPP',
                destination='+1234567890',
            )

    def test_suppression_unique_constraint(self):
        CampaignSuppressionRecord.objects.create(
            business=self.business,
            destination='+1234567890',
            channel_type=CampaignTemplate.ChannelType.WHATSAPP,
            reason=CampaignSuppressionRecord.Reason.OPT_OUT,
        )
        with self.assertRaises(IntegrityError):
            CampaignSuppressionRecord.objects.create(
                business=self.business,
                destination='+1234567890',
                channel_type=CampaignTemplate.ChannelType.WHATSAPP,
                reason=CampaignSuppressionRecord.Reason.OPT_OUT,
            )

    def test_campaign_event_str(self):
        campaign = Campaign.objects.create(
            business=self.business,
            name='Event Test',
            channel_type='WHATSAPP',
        )
        event = CampaignEvent.objects.create(
            business=self.business,
            campaign=campaign,
            event_type=CampaignEvent.EventType.CREATED,
            details={'foo': 'bar'},
        )
        self.assertIn('Campaign Created', str(event))
