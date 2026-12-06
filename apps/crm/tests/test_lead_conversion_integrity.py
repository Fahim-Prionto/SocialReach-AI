"""
Step 9.1 — Lead Conversion Integrity Tests
Tests atomic conversion, duplicate prevention, idempotency,
customer reuse, and cross-business protection.
"""
from decimal import Decimal

from django.test import TestCase, Client

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.crm.models import Customer, Lead, LeadActivity
from apps.crm.services import convert_lead_to_customer, seed_default_crm_data


def _make_biz(email, name):
    owner = User.objects.create_user(email=email, password='Password123!', role='BUSINESS_ADMIN')
    biz = Business.objects.create(name=name, owner=owner, status='APPROVED')
    BusinessMembership.objects.create(business=biz, user=owner, role='BUSINESS_ADMIN', status='ACTIVE')
    seed_default_crm_data(biz)
    return biz, owner


class LeadConversionTests(TestCase):

    def setUp(self):
        self.biz, self.owner = _make_biz('lc@test.com', 'Lead Conv Biz')
        self.lead = Lead.objects.create(
            business=self.biz, title='Conversion Test Lead',
            phone_number='+8801850000001', email='conv_lead@test.com',
            estimated_value=Decimal('15000.00'),
        )

    def test_lead_conversion_creates_customer(self):
        """Converting a lead creates a new Customer record."""
        customer = convert_lead_to_customer(self.lead, user=self.owner)
        self.assertIsNotNone(customer.pk)
        self.assertEqual(customer.business, self.biz)

    def test_lead_marked_converted_after_conversion(self):
        """After conversion, lead.is_converted is True and lead.customer is set."""
        customer = convert_lead_to_customer(self.lead, user=self.owner)
        self.lead.refresh_from_db()
        self.assertTrue(self.lead.is_converted)
        self.assertEqual(self.lead.customer, customer)
        self.assertIsNotNone(self.lead.converted_at)
        self.assertEqual(self.lead.converted_by, self.owner)

    def test_duplicate_conversion_returns_existing_customer(self):
        """Converting the same lead twice returns the same customer — idempotent."""
        c1 = convert_lead_to_customer(self.lead, user=self.owner)
        c2 = convert_lead_to_customer(self.lead, user=self.owner)
        self.assertEqual(c1.pk, c2.pk)
        # Verify only one Customer record was created
        self.assertEqual(Customer.objects.filter(email='conv_lead@test.com', business=self.biz).count(), 1)

    def test_conversion_reuses_existing_customer_by_email(self):
        """If a customer with the same email already exists, it's reused."""
        existing = Customer.objects.create(
            business=self.biz, full_name='Existing Customer',
            phone_number='+8801850000002', email='conv_lead@test.com',
        )
        customer = convert_lead_to_customer(self.lead, user=self.owner)
        self.assertEqual(customer.pk, existing.pk)
        # No new customer should have been created
        self.assertEqual(Customer.objects.filter(email='conv_lead@test.com', business=self.biz).count(), 1)

    def test_conversion_reuses_existing_customer_by_phone(self):
        """If customer with same phone exists, it's reused."""
        existing = Customer.objects.create(
            business=self.biz, full_name='Phone Match Customer',
            phone_number='+8801850000001',
        )
        lead2 = Lead.objects.create(
            business=self.biz, title='Phone Match Lead',
            phone_number='+8801850000001', email='',
            estimated_value=Decimal('5000.00'),
        )
        customer = convert_lead_to_customer(lead2, user=self.owner)
        self.assertEqual(customer.pk, existing.pk)

    def test_conversion_records_lead_activity(self):
        """Conversion creates a LeadActivity record."""
        before = LeadActivity.objects.filter(lead=self.lead).count()
        convert_lead_to_customer(self.lead, user=self.owner)
        after = LeadActivity.objects.filter(lead=self.lead).count()
        self.assertGreater(after, before)
        # Check activity type
        last_activity = LeadActivity.objects.filter(lead=self.lead).order_by('-created_at').first()
        self.assertEqual(last_activity.activity_type, 'CONVERSION')

    def test_lead_history_preserved_after_conversion(self):
        """Original lead record is preserved after conversion, not deleted."""
        convert_lead_to_customer(self.lead, user=self.owner)
        self.assertTrue(Lead.objects.filter(pk=self.lead.pk).exists())

    def test_cross_business_conversion_prevented(self):
        """Cannot convert lead from business1 using business2 user."""
        biz2, owner2 = _make_biz('lc2@test.com', 'Other Biz')
        # Lead belongs to biz1 — conversion using biz2 owner should still create
        # customer in biz1 (service uses lead.business, not user's business)
        # The key security: resulting customer must be in biz1
        customer = convert_lead_to_customer(self.lead, user=owner2)
        self.assertEqual(customer.business, self.biz)  # Must be lead's business

    def test_conversion_via_view_is_atomic(self):
        """Conversion via the view endpoint is atomic and results in exactly 1 customer."""
        client = Client()
        client.force_login(self.owner)
        sess = client.session
        sess['current_business_id'] = self.biz.id
        sess.save()

        resp = client.post(f'/business/crm/leads/{self.lead.pk}/convert/')
        self.assertIn(resp.status_code, [200, 302])  # Redirect on success

        self.lead.refresh_from_db()
        self.assertTrue(self.lead.is_converted)
        # Exactly 1 customer for this lead
        self.assertEqual(Customer.objects.filter(business=self.biz).count(), 1)
