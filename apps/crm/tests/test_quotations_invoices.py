"""Tests for Quotations and Invoices in SocialReach AI CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Quotation, QuotationItem, Invoice, InvoiceItem, Sale
from apps.crm.services import recalculate_quotation, recalculate_invoice


class QuotationInvoiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='qi_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Doc Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')

        self.customer = Customer.objects.create(
            business=self.biz,
            full_name='Mehedi Hasan',
            phone_number='+8801777777777',
        )

        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_quotation_creation_and_recalc(self):
        """Test quotation line item arithmetic."""
        q = Quotation.objects.create(
            business=self.biz,
            customer=self.customer,
            quotation_number='QT-2026-0001',
            issue_date='2026-11-27',
        )
        QuotationItem.objects.create(
            quotation=q,
            description='Marketing Campaign Setup',
            quantity=1,
            unit_price=Decimal('15000.00'),
            line_total=Decimal('15000.00'),
        )
        recalculate_quotation(q)
        q.refresh_from_db()
        self.assertEqual(q.total_amount, Decimal('15000.00'))

    def test_quotation_conversion_to_sale(self):
        """Test converting an accepted quotation into a sale order."""
        q = Quotation.objects.create(
            business=self.biz,
            customer=self.customer,
            quotation_number='QT-2026-0002',
            issue_date='2026-11-27',
            status='SENT',
        )
        QuotationItem.objects.create(
            quotation=q,
            description='Web Dev Service',
            quantity=2,
            unit_price=Decimal('10000.00'),
            line_total=Decimal('20000.00'),
        )
        recalculate_quotation(q)

        resp = self.client.post(f'/business/crm/quotations/{q.pk}/convert/')
        self.assertEqual(resp.status_code, 302)
        q.refresh_from_db()
        self.assertEqual(q.status, 'ACCEPTED')
        self.assertIsNotNone(q.converted_sale)
        self.assertEqual(q.converted_sale.total_amount, Decimal('20000.00'))

    def test_invoice_creation_and_recalc(self):
        """Test invoice creation with items."""
        inv = Invoice.objects.create(
            business=self.biz,
            customer=self.customer,
            invoice_number='INV-2026-0001',
            issue_date='2026-11-27',
            due_date='2026-12-10',
        )
        InvoiceItem.objects.create(
            invoice=inv,
            description='Monthly Retainer',
            quantity=1,
            unit_price=Decimal('8000.00'),
            line_total=Decimal('8000.00'),
        )
        recalculate_invoice(inv)
        inv.refresh_from_db()
        self.assertEqual(inv.total_amount, Decimal('8000.00'))
        self.assertEqual(inv.due_amount, Decimal('8000.00'))
