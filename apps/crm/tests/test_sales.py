"""Tests for Sales Management module in SocialReach AI CRM."""
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Sale, SaleItem, ProductService
from apps.crm.services import recalculate_sale


class SalesManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='sales_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Sales Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')

        self.customer = Customer.objects.create(
            business=self.biz,
            full_name='Tanvir Hasan',
            phone_number='+8801555555555',
        )
        self.product = ProductService.objects.create(
            business=self.biz,
            name='Annual SaaS Subscription',
            unit_price=Decimal('12000.00'),
            item_type='SERVICE',
        )

        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_multi_item_sale_calculation(self):
        """Test server-side decimal recalculation across multiple line items."""
        sale = Sale.objects.create(
            business=self.biz,
            customer=self.customer,
            sale_number='SAL-2026-0001',
            sale_date='2026-11-27',
            discount_amount=Decimal('500.00'),
        )
        SaleItem.objects.create(
            sale=sale,
            product=self.product,
            description='Plan A',
            quantity=2,
            unit_price=Decimal('12000.00'),
            line_total=Decimal('24000.00'),
        )
        SaleItem.objects.create(
            sale=sale,
            description='Onboarding Setup',
            quantity=1,
            unit_price=Decimal('3000.00'),
            line_total=Decimal('3000.00'),
        )
        recalculate_sale(sale)
        sale.refresh_from_db()

        self.assertEqual(sale.subtotal, Decimal('27000.00'))
        self.assertEqual(sale.total_amount, Decimal('26500.00'))
        self.assertEqual(sale.due_amount, Decimal('26500.00'))

    def test_sale_creation_via_view(self):
        """Test creating a sale order with line item arrays via form submission."""
        resp = self.client.post('/business/crm/sales/add/', {
            'customer_id': self.customer.id,
            'sale_date': '2026-11-27',
            'discount_amount': '200.00',
            'item_name[]': ['Item Alpha', 'Item Beta'],
            'item_qty[]': ['1', '2'],
            'item_price[]': ['1000.00', '500.00'],
        })
        self.assertEqual(resp.status_code, 302)
        sale = Sale.objects.filter(customer=self.customer).first()
        self.assertIsNotNone(sale)
        self.assertEqual(sale.items.count(), 2)
        # Subtotal: 1000 + 1000 = 2000, Total: 2000 - 200 = 1800
        self.assertEqual(sale.total_amount, Decimal('1800.00'))
