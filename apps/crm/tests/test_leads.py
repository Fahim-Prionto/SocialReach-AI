"""Tests for Lead Management and Pipeline Kanban in SocialReach AI CRM."""
import json
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Lead, PipelineStage, LeadSource, CRMSettings
from apps.crm.services import convert_lead_to_customer, seed_default_crm_data


class LeadManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='lead_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Lead Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')
        seed_default_crm_data(self.biz)

        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_lead_creation_and_defaults(self):
        """Test creating a lead with default pipeline stage."""
        stage = PipelineStage.objects.filter(business=self.biz).first()
        lead = Lead.objects.create(
            business=self.biz,
            title='Inbound Software Inquiry',
            contact_name='Rahim Khan',
            phone_number='+8801811112222',
            email='rahim@example.com',
            stage=stage,
            estimated_value=Decimal('50000.00'),
            priority='HIGH',
        )
        self.assertEqual(lead.name, 'Inbound Software Inquiry')
        self.assertEqual(lead.phone, '+8801811112222')
        self.assertEqual(lead.estimated_value, Decimal('50000.00'))

    def test_kanban_ajax_stage_update(self):
        """Test dragging a lead to another pipeline stage via AJAX."""
        stages = list(PipelineStage.objects.filter(business=self.biz).order_by('sort_order'))
        initial_stage = stages[0]
        target_stage = stages[1]

        lead = Lead.objects.create(
            business=self.biz,
            title='Kanban Move Test',
            stage=initial_stage,
        )

        resp = self.client.post(
            '/business/crm/leads/update-stage/',
            data=json.dumps({'lead_id': lead.id, 'stage_id': target_stage.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('status'), 'success')

        lead.refresh_from_db()
        self.assertEqual(lead.stage_id, target_stage.id)

    def test_lead_conversion_to_customer(self):
        """Test converting a lead into a customer with transactional integrity."""
        lead = Lead.objects.create(
            business=self.biz,
            title='Deal to Convert',
            contact_name='Sadia Rahman',
            phone_number='+8801999888777',
            email='sadia@example.com',
            company_name='Rahman Traders',
            estimated_value=Decimal('25000.00'),
        )
        cust = convert_lead_to_customer(lead=lead, user=self.owner)
        self.assertIsNotNone(cust)
        self.assertEqual(cust.full_name, 'Sadia Rahman')
        self.assertEqual(cust.phone_number, '+8801999888777')
        self.assertEqual(cust.company_name, 'Rahman Traders')

        lead.refresh_from_db()
        self.assertTrue(lead.is_converted)
        self.assertEqual(lead.customer_id, cust.id)

        # Duplicate conversion protection: second call returns the existing customer
        cust2 = convert_lead_to_customer(lead=lead, user=self.owner)
        self.assertEqual(cust.id, cust2.id)
        self.assertEqual(Customer.objects.filter(business=self.biz, phone_number='+8801999888777').count(), 1)
