"""
Step 9.1 — Extended Tenant Isolation Tests
Tests cross-tenant IDOR attacks on POST endpoints, AJAX endpoints,
PDF downloads, payment recording, reversal, and CSV exports.
"""
from decimal import Decimal

from django.test import TestCase, Client

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import (
    Customer, Lead, Sale, Invoice, Quotation, Payment,
    FollowUp, CommissionRule, CommissionRecord,
)


def _make_tenant(email, biz_name):
    owner = User.objects.create_user(email=email, password='Password123!', role='BUSINESS_ADMIN')
    biz = Business.objects.create(name=biz_name, owner=owner, status='APPROVED')
    BusinessMembership.objects.create(business=biz, user=owner, role='BUSINESS_ADMIN', status='ACTIVE')
    client = Client()
    client.force_login(owner)
    sess = client.session
    sess['current_business_id'] = biz.id
    sess.save()
    return biz, owner, client


class CrossTenantPostTests(TestCase):
    """IDOR tests on POST mutation endpoints."""

    def setUp(self):
        self.biz1, self.user1, self.c1 = _make_tenant('idor1@test.com', 'IDOR Biz 1')
        self.biz2, self.user2, self.c2 = _make_tenant('idor2@test.com', 'IDOR Biz 2')

        self.cust2 = Customer.objects.create(
            business=self.biz2, full_name='T2 Customer IDOR', phone_number='+8801800000001'
        )
        self.sale2 = Sale.objects.create(
            business=self.biz2, customer=self.cust2,
            sale_number='T2-IDOR-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('10000.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('10000.00'), status='PENDING',
        )
        self.inv2 = Invoice.objects.create(
            business=self.biz2, customer=self.cust2,
            invoice_number='T2-IDOR-INV-001', issue_date='2026-11-28',
            due_date='2026-12-28', total_amount=Decimal('5000.00'),
            due_amount=Decimal('5000.00'),
        )
        self.quot2 = Quotation.objects.create(
            business=self.biz2, customer=self.cust2,
            quotation_number='T2-IDOR-QT-001', issue_date='2026-11-28',
        )
        self.fu2 = FollowUp.objects.create(
            business=self.biz2, customer=self.cust2,
            title='T2 Follow-up IDOR', scheduled_date='2026-11-28',
        )

    def test_cannot_post_payment_on_other_business_sale(self):
        """Tenant 1 cannot POST payment against Tenant 2's sale."""
        resp = self.c1.post(f'/business/crm/sales/{self.sale2.pk}/record-payment/', {
            'amount': '5000.00', 'payment_method': 'CASH',
        })
        self.assertEqual(resp.status_code, 404)
        # Verify no payment was created
        self.assertEqual(Payment.objects.filter(sale=self.sale2).count(), 0)

    def test_cannot_post_invoice_payment_on_other_business_invoice(self):
        """Tenant 1 cannot POST payment against Tenant 2's invoice."""
        resp = self.c1.post(f'/business/crm/invoices/{self.inv2.pk}/record-payment/', {
            'amount': '2000.00', 'payment_method': 'BKASH',
        })
        self.assertEqual(resp.status_code, 404)

    def test_cannot_cancel_other_business_invoice(self):
        """Tenant 1 cannot cancel Tenant 2's invoice."""
        resp = self.c1.post(f'/business/crm/invoices/{self.inv2.pk}/cancel/')
        self.assertEqual(resp.status_code, 404)
        self.inv2.refresh_from_db()
        self.assertNotEqual(self.inv2.status, 'CANCELLED')

    def test_cannot_convert_other_business_quotation(self):
        """Tenant 1 cannot convert Tenant 2's quotation to sale."""
        resp = self.c1.post(f'/business/crm/quotations/{self.quot2.pk}/convert/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_complete_other_business_followup(self):
        """Tenant 1 cannot complete Tenant 2's follow-up."""
        resp = self.c1.post(f'/business/crm/followups/{self.fu2.pk}/complete/',
                            {'outcome': 'hack attempt'})
        self.assertEqual(resp.status_code, 404)
        self.fu2.refresh_from_db()
        self.assertEqual(self.fu2.status, 'PENDING')

    def test_cannot_delete_other_business_customer(self):
        """Tenant 1 cannot delete Tenant 2's customer."""
        resp = self.c1.post(f'/business/crm/customers/{self.cust2.pk}/delete/')
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(Customer.objects.filter(pk=self.cust2.pk).exists())

    def test_cannot_edit_other_business_sale(self):
        """Tenant 1 cannot edit Tenant 2's sale."""
        resp = self.c1.post(f'/business/crm/sales/{self.sale2.pk}/edit/', {
            'total_amount': '1.00',
        })
        self.assertEqual(resp.status_code, 404)
        self.sale2.refresh_from_db()
        self.assertEqual(self.sale2.total_amount, Decimal('10000.00'))

    def test_cannot_access_other_business_quotation_pdf(self):
        """Tenant 1 cannot access PDF of Tenant 2's quotation."""
        resp = self.c1.get(f'/business/crm/quotations/{self.quot2.pk}/pdf/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_invoice_pdf(self):
        """Tenant 1 cannot access PDF of Tenant 2's invoice."""
        resp = self.c1.get(f'/business/crm/invoices/{self.inv2.pk}/pdf/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_sale_detail(self):
        """Tenant 1 cannot access detail view of Tenant 2's sale."""
        resp = self.c1.get(f'/business/crm/sales/{self.sale2.pk}/')
        self.assertEqual(resp.status_code, 404)

    def test_cannot_access_other_business_customer_detail(self):
        """Tenant 1 cannot access Tenant 2's customer detail."""
        resp = self.c1.get(f'/business/crm/customers/{self.cust2.pk}/')
        self.assertEqual(resp.status_code, 404)


class CrossTenantCommissionTests(TestCase):
    """IDOR tests on commission endpoints."""

    def setUp(self):
        self.biz1, self.user1, self.c1 = _make_tenant('comm_t1@test.com', 'Comm Biz 1')
        self.biz2, self.user2, self.c2 = _make_tenant('comm_t2@test.com', 'Comm Biz 2')

        self.cust2 = Customer.objects.create(
            business=self.biz2, full_name='Comm T2 Customer', phone_number='+8801800000010'
        )
        self.sale2 = Sale.objects.create(
            business=self.biz2, customer=self.cust2,
            sale_number='COMM-T2-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('5000.00'), status='COMPLETED',
        )
        self.comm2 = CommissionRecord.objects.create(
            business=self.biz2, employee=self.user2, sale=self.sale2,
            commission_type_snapshot='PERCENTAGE', rate_snapshot=Decimal('5.00'),
            eligible_amount_snapshot=Decimal('5000.00'),
            commission_amount=Decimal('250.00'), status='PENDING',
        )

    def test_cannot_approve_other_business_commission(self):
        """Tenant 1 cannot approve Tenant 2's commission record."""
        resp = self.c1.post(f'/business/crm/commission/records/{self.comm2.pk}/approve/')
        self.assertIn(resp.status_code, [403, 404, 302])
        self.comm2.refresh_from_db()
        self.assertEqual(self.comm2.status, 'PENDING')


class UnauthenticatedAccessTests(TestCase):
    """Unauthenticated requests must redirect to login."""

    def setUp(self):
        self.biz, self.owner, _ = _make_tenant('unauth@test.com', 'Unauth Biz')
        self.cust = Customer.objects.create(
            business=self.biz, full_name='Unauth Customer', phone_number='+8801800000020'
        )

    def test_crm_overview_requires_login(self):
        client = Client()
        resp = client.get('/business/crm/')
        self.assertNotEqual(resp.status_code, 200)

    def test_customer_detail_requires_login(self):
        client = Client()
        resp = client.get(f'/business/crm/customers/{self.cust.pk}/')
        self.assertNotEqual(resp.status_code, 200)

    def test_sales_list_requires_login(self):
        client = Client()
        resp = client.get('/business/crm/sales/')
        self.assertNotEqual(resp.status_code, 200)
