"""
Tests for CampaignAnalyticsService: dashboard metrics, channel breakdown, funnel progression.
"""
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.businesses.models import Business
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.campaigns.services.analytics_service import CampaignAnalyticsService

User = get_user_model()


class CampaignAnalyticsServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='analytics@example.com',
            password='password123',
        )
        self.business_a = Business.objects.create(
            name='Alpha Analytics',
            owner=self.user,
        )
        self.business_b = Business.objects.create(
            name='Beta Analytics',
            owner=self.user,
        )

        # Create campaigns for business A
        self.c1 = Campaign.objects.create(
            business=self.business_a,
            name='Campaign 1',
            channel_type='WHATSAPP',
            status=Campaign.Status.COMPLETED,
            total_recipients=100,
            sent_count=100,
            delivered_count=90,
            read_count=45,
            replied_count=18,
            failed_count=0,
            conversion_count=5,
            total_revenue=Decimal('250.00'),
        )
        self.c2 = Campaign.objects.create(
            business=self.business_a,
            name='Campaign 2',
            channel_type='FACEBOOK',
            status=Campaign.Status.SCHEDULED,
            total_recipients=50,
        )

        # Campaign for business B
        Campaign.objects.create(
            business=self.business_b,
            name='Campaign B',
            channel_type='WHATSAPP',
            status=Campaign.Status.COMPLETED,
            sent_count=500,
        )

    def test_get_dashboard_summary(self):
        summary = CampaignAnalyticsService.get_dashboard_summary(self.business_a)
        self.assertEqual(summary['total_campaigns'], 2)
        self.assertEqual(summary['completed_count'], 1)
        self.assertEqual(summary['scheduled_count'], 1)
        self.assertEqual(summary['sent_count'], 100)
        self.assertEqual(summary['delivered_count'], 90)
        self.assertEqual(summary['read_count'], 45)
        self.assertEqual(summary['replied_count'], 18)
        self.assertEqual(summary['delivery_rate'], Decimal('90.00'))
        self.assertEqual(summary['read_rate'], Decimal('50.00'))
        self.assertEqual(summary['reply_rate'], Decimal('20.00'))

    def test_get_channel_breakdown(self):
        breakdown = CampaignAnalyticsService.get_channel_breakdown(self.business_a)
        channels = {b['channel_type']: b for b in breakdown}
        self.assertIn('WHATSAPP', channels)
        self.assertIn('FACEBOOK', channels)
        self.assertEqual(channels['WHATSAPP']['sent_count'], 100)

    def test_get_campaign_funnel(self):
        funnel = CampaignAnalyticsService.get_campaign_funnel(self.c1)
        self.assertIsInstance(funnel, dict)
        self.assertIn('steps', funnel)
        steps = funnel['steps']
        self.assertEqual(len(steps), 7)
        step_names = [step['name'] for step in steps]
        self.assertIn('Targeted Audience', step_names)
        self.assertIn('Confirmed Delivered', step_names)
