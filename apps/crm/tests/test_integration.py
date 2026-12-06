"""Integration tests for Unified Inbox & Automation with CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.crm.models import Customer, Lead, CRMSettings
from apps.crm.services import seed_default_crm_data


class CRMIntegrationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='integ_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Integ Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')
        seed_default_crm_data(self.biz)

        # Existing contact from WhatsApp/Messenger
        self.contact = Contact.objects.create(
            business=self.biz,
            name='WhatsApp Lead Contact',
            phone='+8801912345678',
            status=Contact.Status.LEAD,
        )

        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_create_lead_from_inbox_params(self):
        """Test creating a lead linked to an existing contact and conversation."""
        resp = self.client.post('/business/crm/leads/add/', {
            'name': 'WhatsApp Deal Inquiry',
            'phone': self.contact.phone,
            'contact_id': self.contact.id,
            'estimated_value': '15000.00',
            'priority': 'HIGH',
        })
        self.assertEqual(resp.status_code, 302)
        lead = Lead.objects.filter(business=self.biz, contact_id=self.contact.id).first()
        self.assertIsNotNone(lead)
        self.assertEqual(lead.title, 'WhatsApp Deal Inquiry')
        self.assertEqual(lead.contact, self.contact)

    def test_seed_default_crm_data_idempotency(self):
        """Test calling seed_default_crm_data multiple times produces exact same clean stages."""
        s1 = seed_default_crm_data(self.biz)
        s2 = seed_default_crm_data(self.biz)
        self.assertEqual(s1['stages_created'], 0)  # already seeded in setUp
        self.assertEqual(s2['stages_created'], 0)
