"""Tests for Employee Targets and Commission System in SocialReach AI CRM."""
from datetime import date
from decimal import Decimal
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Sale, SalesTarget, CommissionRule, CommissionRecord
from apps.crm.services import calculate_commission_for_sale


class CommissionTargetTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='comm_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.agent = User.objects.create_user(email='agent@test.com', password='Password123!', role='TEAM_MEMBER')
        self.biz = Business.objects.create(name='Comm Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')
        BusinessMembership.objects.create(business=self.biz, user=self.agent, role='SALES_AGENT', status='ACTIVE')

        self.customer = Customer.objects.create(business=self.biz, full_name='Arif Hossain', phone_number='+8801333333333')
        self.sale = Sale.objects.create(
            business=self.biz,
            customer=self.customer,
            sale_number='SAL-COMM-001',
            sale_date='2026-11-27',
            total_amount=Decimal('50000.00'),
            paid_amount=Decimal('50000.00'),
            status='COMPLETED',
            assigned_to=self.agent,
        )

    def test_sales_target_progress_calculation(self):
        """Test target progress bar and remaining amount calculation."""
        target = SalesTarget.objects.create(
            business=self.biz,
            employee=self.agent,
            period_type='MONTHLY',
            year=2026,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
            target_amount=Decimal('100000.00'),
            achieved_amount=Decimal('50000.00'),
        )
        self.assertEqual(target.remaining_amount, Decimal('50000.00'))
        self.assertEqual(target.achievement_percentage, Decimal('50.00'))

    def test_commission_calculation_and_rate_snapshot(self):
        """Test calculating commission and verifying historical rate preservation."""
        rule = CommissionRule.objects.create(
            business=self.biz,
            name='Standard 5% Commission',
            rule_type='PERCENTAGE',
            rate=Decimal('5.00'),
            calculation_basis='SALE_COMPLETED',
            is_active=True,
        )

        record = calculate_commission_for_sale(sale=self.sale, employee=self.agent)
        self.assertIsNotNone(record)
        # 5% of 50,000 = 2,500
        self.assertEqual(record.commission_amount, Decimal('2500.00'))
        self.assertEqual(record.rate, Decimal('5.00'))

        # Alter rule in future: should NOT change existing record rate
        rule.rate = Decimal('10.00')
        rule.save()

        record.refresh_from_db()
        self.assertEqual(record.commission_amount, Decimal('2500.00'))
        self.assertEqual(record.rate, Decimal('5.00'))

    def test_duplicate_commission_prevention(self):
        """Test that calling calculate_commission_for_sale twice on same sale does not create duplicate."""
        CommissionRule.objects.create(
            business=self.biz,
            name='Standard 5% Commission',
            rule_type='PERCENTAGE',
            rate=Decimal('5.00'),
            calculation_basis='SALE_COMPLETED',
            is_active=True,
        )
        rec1 = calculate_commission_for_sale(sale=self.sale, employee=self.agent)
        rec2 = calculate_commission_for_sale(sale=self.sale, employee=self.agent)
        self.assertEqual(rec1.id, rec2.id)
        self.assertEqual(CommissionRecord.objects.filter(sale=self.sale, employee=self.agent).count(), 1)
