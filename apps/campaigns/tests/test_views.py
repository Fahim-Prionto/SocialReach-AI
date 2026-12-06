"""
Tests for apps.campaigns views: authentication, dashboard, campaign create wizard,
IDOR security isolation, template management, AJAX audience preview.
"""
import json
from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse

from apps.businesses.models import Business, BusinessMembership
from apps.integrations.models import ChannelConnection
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignTemplate,
    AudienceSegment,
    CampaignSettings,
)
from apps.crm.models import Customer

User = get_user_model()


class CampaignViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='viewadmin@example.com',
            password='password123',
            role='BUSINESS_ADMIN',
        )
        self.business = Business.objects.create(
            name='View Test Corp',
            owner=self.user,
            is_active=True,
        )
        self.membership = BusinessMembership.objects.create(
            business=self.business,
            user=self.user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Other business and user for IDOR testing
        self.other_user = User.objects.create_user(
            email='otheruser@example.com',
            password='password123',
            role='BUSINESS_ADMIN',
        )
        self.other_business = Business.objects.create(
            name='Other Corp',
            owner=self.other_user,
            is_active=True,
        )
        BusinessMembership.objects.create(
            business=self.other_business,
            user=self.other_user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Set session
        self.client.force_login(self.user)
        session = self.client.session
        session['current_business_id'] = self.business.id
        session.save()

    def test_campaign_dashboard_unauthenticated_redirects(self):
        self.client.logout()
        response = self.client.get(reverse('campaign_dashboard'))
        self.assertEqual(response.status_code, 302)

    def test_campaign_dashboard_authenticated(self):
        response = self.client.get(reverse('campaign_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'campaigns/dashboard.html')

    def test_campaign_create_get(self):
        response = self.client.get(reverse('campaign_create'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'campaigns/wizard.html')

    def test_campaign_detail_view(self):
        campaign = Campaign.objects.create(
            business=self.business,
            name='My Detail Campaign',
            channel_type='WHATSAPP',
            status=Campaign.Status.DRAFT,
        )
        response = self.client.get(reverse('campaign_detail', args=[campaign.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'campaigns/detail.html')

    def test_idor_cross_tenant_campaign_detail_forbidden_or_404(self):
        # Campaign belonging to other_business
        other_campaign = Campaign.objects.create(
            business=self.other_business,
            name='Secret Other Campaign',
            channel_type='WHATSAPP',
        )
        # Authenticated as self.user (View Test Corp)
        response = self.client.get(reverse('campaign_detail', args=[other_campaign.pk]))
        self.assertIn(response.status_code, [403, 404])

    def test_campaign_settings_view(self):
        response = self.client.get(reverse('campaign_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'campaigns/settings.html')

    def test_api_preview_audience(self):
        Customer.objects.create(
            business=self.business,
            full_name='Preview User',
            phone_number='+15559998888',
            category='VIP',
        )
        payload = {
            'channel_type': 'WHATSAPP',
            'customer_categories': ['VIP'],
        }
        response = self.client.post(
            reverse('campaign_api_preview_audience'),
            data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('eligible_count', data)
        self.assertGreaterEqual(data['eligible_count'], 1)
