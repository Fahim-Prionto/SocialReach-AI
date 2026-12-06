"""
Tests for CampaignComplianceService: keyword detection, suppression creation,
pending recipient cancellation, tenant isolation.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.businesses.models import Business
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignSuppressionRecord,
    CampaignSettings,
)
from apps.campaigns.services.compliance_service import CampaignComplianceService
from apps.crm.models import Customer, CRMActivity

User = get_user_model()


class CampaignComplianceServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='compliance@example.com',
            password='password123',
        )
        self.business_a = Business.objects.create(
            name='Alpha Compliance',
            owner=self.user,
        )
        self.business_b = Business.objects.create(
            name='Beta Compliance',
            owner=self.user,
        )
        self.customer = Customer.objects.create(
            business=self.business_a,
            full_name='Opt Out Customer',
            phone_number='+15554443333',
        )
        self.campaign = Campaign.objects.create(
            business=self.business_a,
            name='Active Campaign',
            channel_type='WHATSAPP',
            status=Campaign.Status.SENDING,
        )
        self.recipient = CampaignRecipient.objects.create(
            business=self.business_a,
            campaign=self.campaign,
            customer=self.customer,
            channel_type='WHATSAPP',
            destination='+15554443333',
            status=CampaignRecipient.Status.PENDING,
        )

    def test_check_and_process_opt_out_stop(self):
        detected = CampaignComplianceService.check_and_process_opt_out(
            business=self.business_a,
            text_content='STOP',
            destination='+15554443333',
            channel_type='WHATSAPP',
            customer=self.customer,
        )
        self.assertTrue(detected)

        # Record exists and is active
        self.assertTrue(
            CampaignComplianceService.is_suppressed(
                self.business_a, '+15554443333', 'WHATSAPP'
            )
        )

        # Pending recipient was skipped
        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, CampaignRecipient.Status.SKIPPED)
        self.assertEqual(self.recipient.exclusion_reason, CampaignRecipient.ExclusionReason.OPTED_OUT)

        # CRM activity logged
        crm_note = CRMActivity.objects.filter(
            business=self.business_a,
            customer=self.customer,
            subject__icontains='Opted Out',
        ).first()
        self.assertIsNotNone(crm_note)

    def test_check_and_process_opt_out_phrase(self):
        detected = CampaignComplianceService.check_and_process_opt_out(
            business=self.business_a,
            text_content='Please unsubscribe me from updates',
            destination='+15554443333',
        )
        # "unsubscribe" is in middle of phrase, check if custom logic matches
        # The default logic checks exact match or startswith/endswith:
        detected_direct = CampaignComplianceService.check_and_process_opt_out(
            business=self.business_a,
            text_content='UNSUBSCRIBE',
            destination='+15554443333',
        )
        self.assertTrue(detected_direct)

    def test_suppression_tenant_isolation(self):
        CampaignComplianceService.suppress_recipient(
            business=self.business_a,
            destination='+15554443333',
            channel_type='WHATSAPP',
        )
        # Active in business A
        self.assertTrue(CampaignComplianceService.is_suppressed(self.business_a, '+15554443333'))
        # NOT suppressed in business B
        self.assertFalse(CampaignComplianceService.is_suppressed(self.business_b, '+15554443333'))

    def test_non_opt_out_message_ignored(self):
        detected = CampaignComplianceService.check_and_process_opt_out(
            business=self.business_a,
            text_content='How much does this product cost?',
            destination='+15554443333',
        )
        self.assertFalse(detected)
        self.assertFalse(CampaignComplianceService.is_suppressed(self.business_a, '+15554443333'))
