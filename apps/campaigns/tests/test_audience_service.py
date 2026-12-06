"""
Tests for CampaignAudienceService: preview, compilation, deduplication, suppression filtering, personalization.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.businesses.models import Business
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    AudienceSegment,
    CampaignSuppressionRecord,
    CampaignTemplate,
)
from apps.campaigns.services.audience_service import CampaignAudienceService
from apps.crm.models import Customer, Lead
from apps.contacts.models import Contact

User = get_user_model()


class CampaignAudienceServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='audiencetester@example.com',
            password='password123',
        )
        self.business_a = Business.objects.create(
            name='Alpha Corp',
            owner=self.user,
        )
        self.business_b = Business.objects.create(
            name='Beta LLC',
            owner=self.user,
        )

        # Create customers for business A
        self.cust1 = Customer.objects.create(
            business=self.business_a,
            full_name='Alice Smith',
            phone_number='+15551234567',
            email='alice@example.com',
            category='VIP',
        )
        self.cust2 = Customer.objects.create(
            business=self.business_a,
            full_name='Bob Jones',
            phone_number='+15559876543',
            email='bob@example.com',
            category='REGULAR',
        )
        self.cust3_no_phone = Customer.objects.create(
            business=self.business_a,
            full_name='Charlie NoPhone',
            phone_number='',
            email='charlie@example.com',
            category='VIP',
        )

        # Customer for business B (tenant isolation test)
        self.cust_b = Customer.objects.create(
            business=self.business_b,
            full_name='David OtherBusiness',
            phone_number='+15550009999',
            category='VIP',
        )

    def test_preview_audience_counts(self):
        preview = CampaignAudienceService.preview_audience(
            business=self.business_a,
            channel_type='WHATSAPP',
            criteria={'customer_categories': ['VIP', 'REGULAR']},
        )
        # cust1 and cust2 are eligible, cust3 has no phone
        self.assertEqual(preview['eligible_count'], 2)
        self.assertEqual(preview['excluded_count'], 1)
        self.assertEqual(preview['exclusion_breakdown']['NO_DESTINATION'], 1)

    def test_preview_audience_suppression(self):
        # Suppress Alice
        CampaignSuppressionRecord.objects.create(
            business=self.business_a,
            destination='+15551234567',
            channel_type=CampaignTemplate.ChannelType.WHATSAPP,
            reason=CampaignSuppressionRecord.Reason.OPT_OUT,
        )
        preview = CampaignAudienceService.preview_audience(
            business=self.business_a,
            channel_type='WHATSAPP',
            criteria={'customer_categories': ['VIP']},
        )
        # Alice is suppressed, Charlie has no phone
        self.assertEqual(preview['eligible_count'], 0)
        self.assertEqual(preview['excluded_count'], 2)
        self.assertEqual(preview['exclusion_breakdown']['SUPPRESSED'], 1)

    def test_tenant_isolation_in_audience_resolution(self):
        # Business A should not see Business B's customers
        preview = CampaignAudienceService.preview_audience(
            business=self.business_a,
            channel_type='WHATSAPP',
            criteria={'customer_categories': ['VIP']},
        )
        # Should only find cust1 (eligible) and cust3 (no phone), NOT cust_b
        self.assertEqual(preview['total_targets'], 2)

    def test_compile_campaign_recipients(self):
        campaign = Campaign.objects.create(
            business=self.business_a,
            name='Test Broadcast',
            channel_type='WHATSAPP',
            message_body='Hello {{first_name}}, greeting from {{business_name}}!',
            audience_criteria={'customer_categories': ['VIP', 'REGULAR']},
        )
        eligible, excluded = CampaignAudienceService.compile_campaign_recipients(campaign)
        self.assertEqual(eligible, 2)
        self.assertEqual(excluded, 1)

        recipients = CampaignRecipient.objects.filter(campaign=campaign)
        self.assertEqual(recipients.count(), 3)

        pending_alice = recipients.filter(destination='+15551234567').first()
        self.assertIsNotNone(pending_alice)
        self.assertEqual(pending_alice.status, CampaignRecipient.Status.PENDING)
        self.assertIn('Hello Alice', pending_alice.rendered_content)
        self.assertIn('greeting from Alpha Corp', pending_alice.rendered_content)

    def test_render_personalized_content_fallbacks(self):
        rendered = CampaignAudienceService.render_personalized_content(
            template_text='Hi {{first_name}} at {{company}}',
            target={},
            business=self.business_a,
        )
        self.assertIn('Hi Valued Customer', rendered)
