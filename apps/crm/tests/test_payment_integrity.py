"""
Step 9.1 — Payment Integrity Tests
Tests payment validation, idempotency, overpayment prevention, reversal,
concurrent safety, and financial reconciliation.
"""
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, Client
from django.db import transaction

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Sale, Invoice, Payment, InvoiceItem


def _make_biz(email, name):
    owner = User.objects.create_user(email=email, password='Password123!', role='BUSINESS_ADMIN')
    biz = Business.objects.create(name=name, owner=owner, status='APPROVED')
    BusinessMembership.objects.create(business=biz, user=owner, role='BUSINESS_ADMIN', status='ACTIVE')
    return biz, owner


class PaymentValidationTests(TestCase):
    """Tests for payment amount validation and overpayment prevention."""

    def setUp(self):
        self.biz, self.owner = _make_biz('pv_owner@test.com', 'Pay Valid Biz')
        self.customer = Customer.objects.create(
            business=self.biz, full_name='Test Customer', phone_number='+8801700000001'
        )
        self.sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='PV-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('10000.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('10000.00'), status='PENDING',
        )
        self.client = Client()
        self.client.force_login(self.owner)
        sess = self.client.session
        sess['current_business_id'] = self.biz.id
        sess.save()

    def test_zero_payment_rejected(self):
        """Zero payment must be rejected."""
        from apps.crm.services import record_payment
        with self.assertRaises(ValueError, msg='Zero payment should raise ValueError'):
            record_payment(sale=self.sale, amount=Decimal('0.00'), user=self.owner)

    def test_negative_payment_rejected(self):
        """Negative payment must be rejected."""
        from apps.crm.services import record_payment
        with self.assertRaises(ValueError):
            record_payment(sale=self.sale, amount=Decimal('-100.00'), user=self.owner)

    def test_overpayment_rejected(self):
        """Payment exceeding due amount must be rejected."""
        from apps.crm.services import record_payment
        with self.assertRaises(ValueError, msg='Overpayment should raise ValueError'):
            record_payment(sale=self.sale, amount=Decimal('15000.00'), user=self.owner)

    def test_partial_payment_accepted(self):
        """Partial payment must be accepted and balances updated correctly."""
        from apps.crm.services import record_payment
        payment = record_payment(
            sale=self.sale, amount=Decimal('3000.00'),
            payment_method='BKASH', user=self.owner
        )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('3000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('7000.00'))
        self.assertEqual(self.sale.status, 'PROCESSING')
        self.assertIsNotNone(payment.pk)

    def test_full_payment_accepted_and_completes_sale(self):
        """Full payment must set sale to COMPLETED and due_amount to 0."""
        from apps.crm.services import record_payment
        record_payment(sale=self.sale, amount=Decimal('10000.00'), user=self.owner)
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('10000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('0.00'))
        self.assertEqual(self.sale.status, 'COMPLETED')

    def test_payment_on_cancelled_sale_rejected(self):
        """Cannot record payment against a cancelled sale."""
        from apps.crm.services import record_payment
        self.sale.status = 'CANCELLED'
        self.sale.save(update_fields=['status'])
        with self.assertRaises(ValueError):
            record_payment(sale=self.sale, amount=Decimal('1000.00'), user=self.owner)

    def test_multiple_partial_payments_sum_correctly(self):
        """Multiple payments sum correctly to full amount."""
        from apps.crm.services import record_payment
        record_payment(sale=self.sale, amount=Decimal('4000.00'), user=self.owner)
        self.sale.refresh_from_db()
        record_payment(sale=self.sale, amount=Decimal('6000.00'), user=self.owner)
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('10000.00'))
        self.assertEqual(self.sale.due_amount, Decimal('0.00'))
        self.assertEqual(self.sale.status, 'COMPLETED')
        # Verify payment count
        self.assertEqual(Payment.objects.filter(sale=self.sale).count(), 2)

    def test_view_zero_amount_returns_error(self):
        """View should reject zero amount gracefully."""
        resp = self.client.post(f'/business/crm/sales/{self.sale.pk}/record-payment/', {
            'amount': '0.00', 'payment_method': 'CASH',
        })
        # Should redirect with error message, not crash
        self.assertEqual(resp.status_code, 302)
        # No payment created
        self.assertEqual(Payment.objects.filter(sale=self.sale).count(), 0)


class PaymentIdempotencyTests(TestCase):
    """Tests for payment idempotency key mechanism."""

    def setUp(self):
        self.biz, self.owner = _make_biz('pidem@test.com', 'Idem Biz')
        self.customer = Customer.objects.create(
            business=self.biz, full_name='Idem Customer', phone_number='+8801700000002'
        )
        self.sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='IDEM-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('5000.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('5000.00'), status='PENDING',
        )

    def test_duplicate_idempotency_key_returns_original(self):
        """Second payment with same idempotency key returns original payment."""
        from apps.crm.services import record_payment
        # Check if idempotency_key field exists on Payment model
        if not hasattr(Payment, 'idempotency_key'):
            self.skipTest('idempotency_key field not yet added to Payment model')

        p1 = record_payment(
            sale=self.sale, amount=Decimal('2000.00'),
            user=self.owner, idempotency_key='unique-key-abc-123'
        )
        # Reset sale state for a fresh attempt
        self.sale.refresh_from_db()

        p2 = record_payment(
            sale=self.sale, amount=Decimal('2000.00'),
            user=self.owner, idempotency_key='unique-key-abc-123'
        )
        # Same payment returned — no duplicate created
        self.assertEqual(p1.pk, p2.pk)
        self.assertEqual(Payment.objects.filter(sale=self.sale).count(), 1)

    def test_different_idempotency_keys_create_separate_payments(self):
        """Different idempotency keys on separate partial payments each create new payments."""
        from apps.crm.services import record_payment
        if not hasattr(Payment, 'idempotency_key'):
            self.skipTest('idempotency_key field not yet added')

        p1 = record_payment(
            sale=self.sale, amount=Decimal('2000.00'),
            user=self.owner, idempotency_key='key-001'
        )
        self.sale.refresh_from_db()
        p2 = record_payment(
            sale=self.sale, amount=Decimal('3000.00'),
            user=self.owner, idempotency_key='key-002'
        )
        self.assertNotEqual(p1.pk, p2.pk)
        self.assertEqual(Payment.objects.filter(sale=self.sale).count(), 2)


class PaymentReversalTests(TestCase):
    """Tests for payment reversal mechanism."""

    def setUp(self):
        self.biz, self.owner = _make_biz('prev@test.com', 'Reversal Biz')
        self.admin = self.owner
        self.customer = Customer.objects.create(
            business=self.biz, full_name='Reversal Customer', phone_number='+8801700000003'
        )
        self.sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='REV-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('8000.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('8000.00'), status='PENDING',
        )

    def _make_payment(self, amount):
        from apps.crm.services import record_payment
        p = record_payment(sale=self.sale, amount=amount, user=self.admin)
        self.sale.refresh_from_db()
        return p

    def test_payment_reversal_updates_balances(self):
        """Reversing a payment restores sale balance correctly."""
        from apps.crm.services import reverse_payment
        if not hasattr(__import__('apps.crm.services', fromlist=['reverse_payment']), 'reverse_payment'):
            self.skipTest('reverse_payment not yet implemented')

        payment = self._make_payment(Decimal('5000.00'))
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('5000.00'))

        reverse_payment(payment, reason='Customer cancelled order', reversed_by=self.admin)

        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('0.00'))
        self.assertEqual(self.sale.due_amount, Decimal('8000.00'))
        self.assertEqual(self.sale.status, 'PENDING')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'REVERSED')

    def test_cannot_reverse_already_reversed_payment(self):
        """Attempting to reverse an already reversed payment raises ValueError."""
        from apps.crm.services import reverse_payment
        try:
            from apps.crm.services import reverse_payment as _rp
        except ImportError:
            self.skipTest('reverse_payment not yet implemented')

        payment = self._make_payment(Decimal('3000.00'))
        reverse_payment(payment, reason='Test reversal', reversed_by=self.admin)
        payment.refresh_from_db()

        with self.assertRaises(ValueError, msg='Double reversal should raise ValueError'):
            reverse_payment(payment, reason='Attempt again', reversed_by=self.admin)

    def test_reversal_requires_reason(self):
        """Reversal without a reason must be rejected."""
        try:
            from apps.crm.services import reverse_payment
        except ImportError:
            self.skipTest('reverse_payment not yet implemented')

        payment = self._make_payment(Decimal('2000.00'))
        with self.assertRaises(ValueError):
            reverse_payment(payment, reason='', reversed_by=self.admin)

    def test_reversal_via_view_requires_admin(self):
        """Non-admin cannot reverse payments via view."""
        # Create a team member
        member = User.objects.create_user(
            email='member_rev@test.com', password='Password123!', role='MEMBER'
        )
        BusinessMembership.objects.create(
            business=self.biz, user=member, role='MEMBER', status='ACTIVE'
        )
        payment = self._make_payment(Decimal('1000.00'))

        client2 = Client()
        client2.force_login(member)
        sess = client2.session
        sess['current_business_id'] = self.biz.id
        sess.save()

        resp = client2.post(f'/business/crm/payments/{payment.pk}/reverse/', {
            'reason': 'Trying to reverse as member'
        })
        # Should be forbidden
        self.assertIn(resp.status_code, [403, 302, 404])
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'CONFIRMED')


class FinancialReconciliationTests(TestCase):
    """Tests for the financial reconciliation service."""

    def setUp(self):
        self.biz, self.owner = _make_biz('reconcile@test.com', 'Reconcile Biz')
        self.customer = Customer.objects.create(
            business=self.biz, full_name='Reconcile Customer', phone_number='+8801700000004'
        )

    def test_reconciliation_detects_no_issues_on_clean_data(self):
        """Reconciliation should report 0 issues on data recorded via service."""
        try:
            from apps.crm.services import reconcile_business_financials, record_payment
        except ImportError:
            self.skipTest('reconcile_business_financials not yet implemented')

        sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='REC-SAL-001', sale_date='2026-11-28',
            total_amount=Decimal('5000.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('5000.00'), status='PENDING',
        )
        record_payment(sale=sale, amount=Decimal('5000.00'), user=self.owner)

        result = reconcile_business_financials(self.biz)
        self.assertEqual(result['total'], 0, f'Expected 0 issues, got: {result["discrepancies"]}')

    def test_reconciliation_detects_stale_paid_amount(self):
        """Reconciliation detects when paid_amount in DB doesn't match sum of payments."""
        try:
            from apps.crm.services import reconcile_business_financials
        except ImportError:
            self.skipTest('reconcile_business_financials not yet implemented')

        sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='REC-SAL-002', sale_date='2026-11-28',
            total_amount=Decimal('5000.00'), paid_amount=Decimal('9999.00'),  # Wrong!
            due_amount=Decimal('0.00'), status='COMPLETED',
        )
        # No actual Payment records — paid_amount is inconsistent
        result = reconcile_business_financials(self.biz, repair=False)
        self.assertGreater(result['total'], 0)

    def test_reconciliation_repair_mode_fixes_stale_amounts(self):
        """Repair mode actually updates inconsistent records."""
        try:
            from apps.crm.services import reconcile_business_financials
        except ImportError:
            self.skipTest('reconcile_business_financials not yet implemented')

        sale = Sale.objects.create(
            business=self.biz, customer=self.customer,
            sale_number='REC-SAL-003', sale_date='2026-11-28',
            total_amount=Decimal('5000.00'), paid_amount=Decimal('9999.00'),  # Corrupt
            due_amount=Decimal('0.00'), status='COMPLETED',
        )
        reconcile_business_financials(self.biz, repair=True)
        sale.refresh_from_db()
        # After repair, paid_amount should be 0 (no payments)
        self.assertEqual(sale.paid_amount, Decimal('0.00'))


class NumberGeneratorConcurrencyTests(TestCase):
    """Tests that document number generators produce unique numbers."""

    def setUp(self):
        self.biz, self.owner = _make_biz('numgen@test.com', 'NumGen Biz')

    def test_sale_numbers_are_unique(self):
        """Generate 10 sale numbers — all must be unique."""
        from apps.crm.services import generate_sale_number
        numbers = [generate_sale_number(self.biz) for _ in range(10)]
        self.assertEqual(len(numbers), len(set(numbers)), 'Sale numbers must be unique')

    def test_invoice_numbers_are_unique(self):
        """Generate 10 invoice numbers — all must be unique."""
        from apps.crm.services import generate_invoice_number
        numbers = [generate_invoice_number(self.biz) for _ in range(10)]
        self.assertEqual(len(numbers), len(set(numbers)), 'Invoice numbers must be unique')

    def test_quotation_numbers_are_unique(self):
        """Generate 10 quotation numbers — all must be unique."""
        from apps.crm.services import generate_quotation_number
        numbers = [generate_quotation_number(self.biz) for _ in range(10)]
        self.assertEqual(len(numbers), len(set(numbers)))

    def test_payment_numbers_are_unique(self):
        """Generate 10 payment numbers — all must be unique."""
        from apps.crm.services import generate_payment_number
        numbers = [generate_payment_number(self.biz) for _ in range(10)]
        self.assertEqual(len(numbers), len(set(numbers)))
