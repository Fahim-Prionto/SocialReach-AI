"""Security and Multi-tenant Isolation Tests for SocialReach AI CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Lead, Sale, Invoice, Quotation, FollowUp, CRMSettings


class CRMSecurityIsolationTests(TestCase):
    def setUp(self):
        # Tenant 1
        self.user1 = User.objects.create_user(email='tenant1@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz1 = Business.objects.create(name='Tenant One', owner=self.user1, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz1, user=self.user1, role='BUSINESS_ADMIN', status='ACTIVE')

        # Tenant 2
        self.user2 = User.objects.create_user(email='tenant2@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz2 = Business.objects.create(name='Tenant Two', owner=self.user2, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz2, user=self.user2, role='BUSINESS_ADMIN', status='ACTIVE')

        # Client 1
        self.client1 = Client()
        self.client1.force_login(self.user1)
        s1 = self.client1.session
        s1['current_business_id'] = self.biz1.id
        s1.save()

        # Tenant 2 private resources
        self.cust2 = Customer.objects.create(business=self.biz2, full_name='T2 Customer', phone_number='+8801999999991')
        self.lead2 = Lead.objects.create(business=self.biz2, title='T2 Lead', estimated_value=Decimal('90000.00'))
        self.sale2 = Sale.objects.create(business=self.biz2, customer=self.cust2, sale_number='T2-SAL-001', sale_date='2026-11-27', total_amount=Decimal('5000.00'))
        self.inv2 = Invoice.objects.create(business=self.biz2, customer=self.cust2, invoice_number='T2-INV-001', issue_date='2026-11-27', due_date='2026-12-27')
        self.quot2 = Quotation.objects.create(business=self.biz2, customer=self.cust2, quotation_number='T2-QT-001', issue_date='2026-11-27')
        self.fu2 = FollowUp.objects.create(business=self.biz2, customer=self.cust2, title='T2 Followup', scheduled_date='2026-11-27')

    def test_cannot_access_other_business_customer(self):
        resp = self.client1.get(f'/business/crm/customers/{self.cust2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_lead(self):
        resp = self.client1.get(f'/business/crm/leads/{self.lead2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_sale(self):
        resp = self.client1.get(f'/business/crm/sales/{self.sale2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_invoice(self):
        resp = self.client1.get(f'/business/crm/invoices/{self.inv2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_quotation(self):
        resp = self.client1.get(f'/business/crm/quotations/{self.quot2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_complete_other_business_followup(self):
        resp = self.client1.post(f'/business/crm/followups/{self.fu2.pk}/complete/')
        self.assertEqual(resp.status_code, 404)
        self.fu2.refresh_from_db()
        self.assertEqual(self.fu2.status, 'PENDING')
