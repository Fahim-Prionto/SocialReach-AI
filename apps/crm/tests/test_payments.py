"""Tests for Payment & Due Tracking in SocialReach AI CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Sale, Payment
from apps.crm.services import record_payment


class PaymentManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='pay_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Payment Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')

        self.customer = Customer.objects.create(
            business=self.biz,
            full_name='Kamrul Islam',
            phone_number='+8801666666666',
        )
        self.sale = Sale.objects.create(
            business=self.biz,
            customer=self.customer,
            sale_number='SAL-PAY-001',
            sale_date='2026-11-27',
            total_amount=Decimal('10000.00'),
            paid_amount=Decimal('0.00'),
            due_amount=Decimal('10000.00'),
            status='PENDING',
        )

        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_partial_and_multiple_payments(self):
        """Test recording partial payment then remainder to achieve full paid status."""
        # 1. First partial payment: 4,000
        p1 = record_payment(
            sale=self.sale,
            amount=Decimal('4000.00'),
            payment_method='BKASH',
            transaction_ref='TRX123456',
            user=self.owner,
        )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('4000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('6000.00'))
        self.assertEqual(self.sale.status, 'PROCESSING')

        # 2. Second remainder payment: 6,000
        p2 = record_payment(
            sale=self.sale,
            amount=Decimal('6000.00'),
            payment_method='BANK_TRANSFER',
            transaction_ref='BANK987654',
            user=self.owner,
        )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('10000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('0.00'))
        self.assertEqual(self.sale.status, 'COMPLETED')

    def test_record_payment_via_view(self):
        """Test payment recording modal POST endpoint."""
        resp = self.client.post(f'/business/crm/sales/{self.sale.pk}/record-payment/', {
            'amount': '5000.00',
            'payment_method': 'NAGAD',
            'transaction_reference': 'NAGAD-999',
        })
        self.assertEqual(resp.status_code, 302)
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('5000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('5000.00'))
        pay = Payment.objects.filter(sale=self.sale).first()
        self.assertIsNotNone(pay)
        self.assertEqual(pay.payment_method, 'NAGAD')
        self.assertEqual(pay.transaction_reference, 'NAGAD-999')
