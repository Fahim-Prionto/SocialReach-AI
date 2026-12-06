"""Tests for Customer Management module in SocialReach AI CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from django.core.files.uploadedfile import SimpleUploadedFile
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, CustomerDocument, CustomerNote, CRMActivity, Sale, CRMSettings


class CustomerManagementTests(TestCase):
    def setUp(self):
        # Business 1
        self.owner1 = User.objects.create_user(email='owner1@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz1 = Business.objects.create(name='Biz One', owner=self.owner1, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz1, user=self.owner1, role='BUSINESS_ADMIN', status='ACTIVE')

        # Business 2
        self.owner2 = User.objects.create_user(email='owner2@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz2 = Business.objects.create(name='Biz Two', owner=self.owner2, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz2, user=self.owner2, role='BUSINESS_ADMIN', status='ACTIVE')

        # Client setup
        self.client1 = Client()
        self.client1.force_login(self.owner1)
        session1 = self.client1.session
        session1['current_business_id'] = self.biz1.id
        session1.save()

    def test_customer_creation_and_properties(self):
        """Test customer creation and normalized property access."""
        c = Customer.objects.create(
            business=self.biz1,
            full_name='Alice Smith',
            phone_number='+8801700000001',
            email='alice@example.com',
            category='INDIVIDUAL',
            status='ACTIVE',
            city='Dhaka',
        )
        self.assertEqual(c.name, 'Alice Smith')
        self.assertEqual(c.phone, '+8801700000001')
        self.assertTrue(c.is_active)
        self.assertEqual(c.total_sales, Decimal('0.00'))

    def test_customer_duplicate_detection(self):
        """Test that duplicate creation warns and does not duplicate records with exact phone."""
        Customer.objects.create(
            business=self.biz1,
            full_name='Alice Smith',
            phone_number='+8801700000001',
            email='alice@example.com',
        )
        # Attempt to post duplicate via view
        resp = self.client1.post('/business/crm/customers/add/', {
            'name': 'Alice Clone',
            'phone': '+8801700000001',
            'email': 'alice.different@example.com',
            'category': 'INDIVIDUAL',
        })
        self.assertEqual(resp.status_code, 200)
        # Count should still be 1
        self.assertEqual(Customer.objects.filter(business=self.biz1).count(), 1)

    def test_customer_activity_logging(self):
        """Test logging activity onto customer timeline."""
        cust = Customer.objects.create(business=self.biz1, full_name='Bob Jones', phone_number='+8801700000002')
        resp = self.client1.post(f'/business/crm/customers/{cust.pk}/log-activity/', {
            'activity_type': 'CALL',
            'subject': 'Introductory product demo',
            'description': 'Client loved the WhatsApp integration features.',
        })
        self.assertEqual(resp.status_code, 302)
        activity = CRMActivity.objects.filter(customer=cust).first()
        self.assertIsNotNone(activity)
        self.assertEqual(activity.title, 'Introductory product demo')
        self.assertEqual(activity.activity_type, 'CALL')

    def test_customer_document_upload(self):
        """Test secure document upload to customer profile."""
        cust = Customer.objects.create(business=self.biz1, full_name='Carol King', phone_number='+8801700000003')
        test_file = SimpleUploadedFile("contract.pdf", b"%PDF-1.4 test contract content", content_type="application/pdf")
        resp = self.client1.post(f'/business/crm/customers/{cust.pk}/upload-doc/', {
            'title': 'Master Service Agreement',
            'file': test_file,
        })
        self.assertEqual(resp.status_code, 302)
        doc = CustomerDocument.objects.filter(customer=cust).first()
        self.assertIsNotNone(doc)
        self.assertEqual(doc.title, 'Master Service Agreement')

    def test_customer_deletion_safety_with_sales(self):
        """Test that customer with active sales cannot be deleted (must deactivate instead)."""
        cust = Customer.objects.create(business=self.biz1, full_name='Dave Miller', phone_number='+8801700000004')
        Sale.objects.create(
            business=self.biz1,
            customer=cust,
            sale_number='SAL-TEST-001',
            sale_date='2026-11-27',
            total_amount=Decimal('500.00'),
            paid_amount=Decimal('500.00'),
            status='COMPLETED',
        )
        resp = self.client1.post(f'/business/crm/customers/{cust.pk}/delete/')
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Customer.objects.filter(id=cust.id).exists())

    def test_customer_cross_tenant_isolation(self):
        """Test that business 1 cannot view or modify business 2 customers."""
        cust2 = Customer.objects.create(business=self.biz2, full_name='Eve Adams', phone_number='+8801700000005')
        # Attempt GET from client 1
        resp = self.client1.get(f'/business/crm/customers/{cust2.pk}/')
        self.assertEqual(resp.status_code, 404)
