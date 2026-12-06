"""
Step 9.1.1 — CRM Integrity Final Audit & Critical Gap Tests.
Covers:
- Database-level payment idempotency constraint & transaction intent validation
- Auditable payment reversals (PaymentReversal model, partial and full reversals)
- Financial reconciliation integrity (item sums, net payments minus reversals, atomic repair)
- Snapshot integrity (customer/business snapshot fields frozen against mutations, PDF views)
- Secure authenticated customer document downloads with multi-tenant isolation & nosniff
- Celery reminder resilience and monthly targets reporting task
- Automation event signal dispatching (CUSTOMER_CREATED, LEAD_STAGE_CHANGED, SALE_COMPLETED)
"""
from decimal import Decimal
from datetime import date
from io import BytesIO
from unittest.mock import patch, MagicMock

from django.test import TestCase, Client, override_settings
from django.db import IntegrityError, transaction
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import (
    Customer, CustomerDocument, Lead, PipelineStage, Sale, SaleItem,
    Invoice, InvoiceItem, Payment, PaymentReversal, Quotation, QuotationItem,
    SalesTarget, FollowUp,
)
from apps.crm.services import (
    record_payment, reverse_payment, reconcile_business_financials,
    recalculate_sale, recalculate_quotation, recalculate_invoice,
)
from apps.crm.tasks import (
    send_followup_reminders, generate_monthly_targets_report,
    dispatch_crm_automation_event,
)


def _setup_test_business(email, name):
    owner = User.objects.create_user(email=email, password='Password123!', role='BUSINESS_ADMIN')
    biz = Business.objects.create(name=name, owner=owner, status='APPROVED')
    BusinessMembership.objects.create(business=biz, user=owner, role='BUSINESS_ADMIN', status='ACTIVE')
    return biz, owner


class PaymentIdempotencyConstraintTests(TestCase):
    """Verifies database-level uniqueness constraint and intent validation."""

    def setUp(self):
        self.biz1, self.owner1 = _setup_test_business('idemp1@test.com', 'Idemp Biz 1')
        self.biz2, self.owner2 = _setup_test_business('idemp2@test.com', 'Idemp Biz 2')

        self.cust1 = Customer.objects.create(
            business=self.biz1, full_name='Cust 1', phone_number='+8801700000010'
        )
        self.sale1 = Sale.objects.create(
            business=self.biz1, customer=self.cust1, sale_number='IDEMP-01',
            sale_date=date.today(), total_amount=Decimal('1000.00'),
            paid_amount=Decimal('0.00'), due_amount=Decimal('1000.00'),
        )

        self.cust2 = Customer.objects.create(
            business=self.biz2, full_name='Cust 2', phone_number='+8801700000020'
        )
        self.sale2 = Sale.objects.create(
            business=self.biz2, customer=self.cust2, sale_number='IDEMP-02',
            sale_date=date.today(), total_amount=Decimal('1000.00'),
            paid_amount=Decimal('0.00'), due_amount=Decimal('1000.00'),
        )

    def test_db_unique_constraint_blocks_duplicate_key(self):
        """Enforces unique constraint on (business, idempotency_key) at the DB level."""
        Payment.objects.create(
            business=self.biz1, payment_number='PAY-ID-01', customer=self.cust1,
            sale=self.sale1, amount=Decimal('100.00'), idempotency_key='KEY-12345'
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Payment.objects.create(
                    business=self.biz1, payment_number='PAY-ID-02', customer=self.cust1,
                    sale=self.sale1, amount=Decimal('100.00'), idempotency_key='KEY-12345'
                )

    def test_empty_idempotency_keys_do_not_collide(self):
        """Multiple payments with empty string idempotency key are permitted."""
        p1 = Payment.objects.create(
            business=self.biz1, payment_number='PAY-BLANK-01', customer=self.cust1,
            sale=self.sale1, amount=Decimal('50.00'), idempotency_key=''
        )
        p2 = Payment.objects.create(
            business=self.biz1, payment_number='PAY-BLANK-02', customer=self.cust1,
            sale=self.sale1, amount=Decimal('50.00'), idempotency_key=''
        )
        self.assertIsNotNone(p1.pk)
        self.assertIsNotNone(p2.pk)

    def test_different_businesses_can_share_idempotency_key(self):
        """Idempotency keys are tenant-scoped: different businesses can use the same key."""
        p1 = Payment.objects.create(
            business=self.biz1, payment_number='PAY-SHARED-01', customer=self.cust1,
            sale=self.sale1, amount=Decimal('200.00'), idempotency_key='SHARED-KEY'
        )
        p2 = Payment.objects.create(
            business=self.biz2, payment_number='PAY-SHARED-02', customer=self.cust2,
            sale=self.sale2, amount=Decimal('200.00'), idempotency_key='SHARED-KEY'
        )
        self.assertEqual(p1.idempotency_key, p2.idempotency_key)
        self.assertNotEqual(p1.business_id, p2.business_id)

    def test_record_payment_idempotency_returns_original(self):
        """Repeated record_payment with identical intent returns original payment."""
        p1 = record_payment(
            sale=self.sale1, amount=Decimal('150.00'), user=self.owner1,
            idempotency_key='IDEMP-REPEAT'
        )
        p2 = record_payment(
            sale=self.sale1, amount=Decimal('150.00'), user=self.owner1,
            idempotency_key='IDEMP-REPEAT'
        )
        self.assertEqual(p1.pk, p2.pk)
        self.assertEqual(Payment.objects.filter(idempotency_key='IDEMP-REPEAT').count(), 1)

    def test_record_payment_idempotency_intent_mismatch_raises_error(self):
        """Reusing key with different amount or sale raises ValueError."""
        record_payment(
            sale=self.sale1, amount=Decimal('150.00'), user=self.owner1,
            idempotency_key='IDEMP-CONFLICT'
        )
        with self.assertRaises(ValueError) as ctx:
            record_payment(
                sale=self.sale1, amount=Decimal('200.00'), user=self.owner1,
                idempotency_key='IDEMP-CONFLICT'
            )
        self.assertIn('conflicting transaction details', str(ctx.exception).lower())


class PaymentReversalAuditTrailTests(TestCase):
    """Verifies PaymentReversal immutable records, partial reversals, and balances."""

    def setUp(self):
        self.biz, self.owner = _setup_test_business('rev_test@test.com', 'Reversal Biz')
        self.cust = Customer.objects.create(
            business=self.biz, full_name='Rev Cust', phone_number='+8801700000030'
        )
        self.sale = Sale.objects.create(
            business=self.biz, customer=self.cust, sale_number='REV-SAL-01',
            sale_date=date.today(), total_amount=Decimal('500.00'),
            paid_amount=Decimal('0.00'), due_amount=Decimal('500.00'),
        )
        self.payment = record_payment(
            sale=self.sale, amount=Decimal('500.00'), user=self.owner
        )

    def test_full_reversal_creates_audit_record(self):
        """Full reversal sets status to REVERSED and creates PaymentReversal record."""
        rev_payment = reverse_payment(
            payment=self.payment, reason='Customer return', reversed_by=self.owner
        )
        self.assertEqual(rev_payment.status, Payment.Status.REVERSED)
        self.assertEqual(rev_payment.remaining_reversible_amount, Decimal('0.00'))

        # Check PaymentReversal audit record
        reversal = PaymentReversal.objects.filter(payment=self.payment).first()
        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.amount, Decimal('500.00'))
        self.assertEqual(reversal.reason, 'Customer return')
        self.assertEqual(reversal.reversed_by, self.owner)
        self.assertEqual(reversal.business, self.biz)

        # Check Sale balances
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('0.00'))
        self.assertEqual(self.sale.due_amount, Decimal('500.00'))

    def test_partial_reversal_support(self):
        """Partial reversal sets status PARTIALLY_REVERSED and retains remaining amount."""
        reverse_payment(
            payment=self.payment, reason='Partial refund $200',
            reversed_by=self.owner, amount=Decimal('200.00')
        )
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PARTIALLY_REVERSED)
        self.assertEqual(self.payment.total_reversed, Decimal('200.00'))
        self.assertEqual(self.payment.remaining_reversible_amount, Decimal('300.00'))

        # Sale balances must reflect net $300 paid
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('300.00'))
        self.assertEqual(self.sale.due_amount, Decimal('200.00'))

        # Perform second partial reversal for $100
        reverse_payment(
            payment=self.payment, reason='Second refund $100',
            reversed_by=self.owner, amount=Decimal('100.00')
        )
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.total_reversed, Decimal('300.00'))
        self.assertEqual(self.payment.remaining_reversible_amount, Decimal('200.00'))

        self.sale.refresh_from_db()
        self.assertEqual(self.sale.paid_amount, Decimal('200.00'))
        self.assertEqual(self.sale.due_amount, Decimal('300.00'))

    def test_reversal_exceeding_remaining_amount_raises_error(self):
        """Cannot reverse more than remaining reversible amount."""
        with self.assertRaises(ValueError) as ctx:
            reverse_payment(
                payment=self.payment, reason='Excessive',
                reversed_by=self.owner, amount=Decimal('600.00')
            )
        self.assertIn('exceeds remaining reversible', str(ctx.exception).lower())

    def test_reversing_fully_reversed_payment_raises_error(self):
        """Attempting to reverse an already fully reversed payment is rejected."""
        reverse_payment(
            payment=self.payment, reason='Full refund', reversed_by=self.owner
        )
        with self.assertRaises(ValueError) as ctx:
            reverse_payment(
                payment=self.payment, reason='Duplicate attempt', reversed_by=self.owner
            )
        self.assertIn('already been fully reversed', str(ctx.exception).lower())


    def test_reversal_via_view_with_partial_amount(self):
        """Business admin can reverse partial payment via HTTP POST view."""
        client = Client()
        client.force_login(self.owner)
        session = client.session
        session['current_business_id'] = self.biz.id
        session.save()

        url = f"/business/crm/payments/{self.payment.id}/reverse/"
        resp = client.post(url, {'reason': 'View partial refund', 'amount': '150.00'})
        self.assertEqual(resp.status_code, 302)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PARTIALLY_REVERSED)
        self.assertEqual(self.payment.total_reversed, Decimal('150.00'))


class FinancialReconciliationTests(TestCase):
    """Verifies financial reconciliation detects corrupted totals and factor in reversals."""

    def setUp(self):
        self.biz, self.owner = _setup_test_business('reconcile@test.com', 'Reconcile Biz')
        self.cust = Customer.objects.create(
            business=self.biz, full_name='Reconcile Cust', phone_number='+8801700000040'
        )
        self.sale = Sale.objects.create(
            business=self.biz, customer=self.cust, sale_number='REC-SAL-01',
            sale_date=date.today(), subtotal=Decimal('200.00'),
            total_amount=Decimal('200.00'), paid_amount=Decimal('0.00'),
            due_amount=Decimal('200.00'),
        )
        SaleItem.objects.create(
            sale=self.sale, name='Item 1', quantity=Decimal('2.00'),
            unit_price=Decimal('100.00'), line_total=Decimal('200.00'),
        )
        self.payment = record_payment(
            sale=self.sale, amount=Decimal('200.00'), user=self.owner
        )

    def test_reconciliation_detects_corrupted_sale_subtotal(self):
        """Reconciliation flags sale where subtotal doesn't match line items."""
        # Intentionally corrupt sale subtotal and total
        Sale.objects.filter(pk=self.sale.pk).update(subtotal=Decimal('500.00'), total_amount=Decimal('500.00'))

        report = reconcile_business_financials(self.biz, repair=False)
        self.assertGreater(report['total'], 0)
        self.assertTrue(any(d['type'] == 'SALE_TOTAL_MISMATCH' for d in report['discrepancies']))

    def test_reconciliation_repairs_discrepancies(self):
        """Reconciliation with repair=True repairs sale and balances atomically."""
        Sale.objects.filter(pk=self.sale.pk).update(subtotal=Decimal('999.00'), total_amount=Decimal('999.00'))

        report = reconcile_business_financials(self.biz, repair=True)
        self.assertTrue(report['repaired'])

        self.sale.refresh_from_db()
        self.assertEqual(self.sale.subtotal, Decimal('200.00'))
        self.assertEqual(self.sale.total_amount, Decimal('200.00'))
        self.assertEqual(self.sale.paid_amount, Decimal('200.00'))
        self.assertEqual(self.sale.due_amount, Decimal('0.00'))


class SnapshotIntegrityTests(TestCase):
    """Verifies that quotation and invoice snapshots freeze party details."""

    def setUp(self):
        self.biz, self.owner = _setup_test_business('snap@test.com', 'Snapshot Biz')
        self.cust = Customer.objects.create(
            business=self.biz, full_name='Original Customer', phone_number='+8801700000050',
            street_address='123 Main St', email='orig@cust.com'
        )

    def test_quotation_and_invoice_freeze_customer_snapshot(self):
        """Quotation and Invoice retain original snapshots even if Customer is updated."""
        q = Quotation.objects.create(
            business=self.biz, quotation_number='QT-SNAP-01', customer=self.cust,
            issue_date=date.today(),
        )
        QuotationItem.objects.create(
            quotation=q, name='Service', quantity=Decimal('1.00'),
            unit_price=Decimal('100.00'), line_total=Decimal('100.00')
        )
        recalculate_quotation(q)

        inv = Invoice.objects.create(
            business=self.biz, invoice_number='INV-SNAP-01', customer=self.cust,
            issue_date=date.today(),
        )
        InvoiceItem.objects.create(
            invoice=inv, name='Service', quantity=Decimal('1.00'),
            unit_price=Decimal('100.00'), line_total=Decimal('100.00')
        )
        recalculate_invoice(inv)

        self.assertEqual(q.customer_name_snapshot, 'Original Customer')
        self.assertEqual(inv.customer_name_snapshot, 'Original Customer')

        # Update customer in database
        self.cust.full_name = 'Renamed Customer LLC'
        self.cust.phone_number = '+8801999999999'
        self.cust.save()

        # Reload quotation and invoice — snapshots must remain unchanged
        q.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(q.customer_name_snapshot, 'Original Customer')
        self.assertEqual(inv.customer_name_snapshot, 'Original Customer')

    def test_pdf_views_render_snapshot(self):
        """PDF views render customer snapshots properly."""
        inv = Invoice.objects.create(
            business=self.biz, invoice_number='INV-PDF-01', customer=self.cust,
            issue_date=date.today(),
        )
        InvoiceItem.objects.create(
            invoice=inv, name='Design', quantity=Decimal('1.00'),
            unit_price=Decimal('250.00'), line_total=Decimal('250.00')
        )
        recalculate_invoice(inv)

        client = Client()
        client.force_login(self.owner)
        sess = client.session
        sess['current_business_id'] = self.biz.id
        sess.save()

        resp = client.get(f"/business/crm/invoices/{inv.id}/pdf/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Original Customer', resp.content)


class CustomerDocumentSecurityTests(TestCase):
    """Verifies authenticated download endpoint with multi-tenant access checks and headers."""

    def setUp(self):
        self.biz1, self.owner1 = _setup_test_business('doc1@test.com', 'Doc Biz 1')
        self.biz2, self.owner2 = _setup_test_business('doc2@test.com', 'Doc Biz 2')

        self.cust1 = Customer.objects.create(
            business=self.biz1, full_name='Doc Cust 1', phone_number='+8801700000061'
        )
        uploaded = SimpleUploadedFile(
            "contract.pdf", b"%PDF-1.4 sample contract text", content_type="application/pdf"
        )
        self.doc1 = CustomerDocument.objects.create(
            customer=self.cust1,
            name="Service Contract",
            file=uploaded,
            file_size=len(b"%PDF-1.4 sample contract text"),
            uploaded_by=self.owner1,
        )

    def test_authenticated_tenant_member_can_download(self):
        """Owner of the business can download the document with security headers."""
        client = Client()
        client.force_login(self.owner1)
        sess = client.session
        sess['current_business_id'] = self.biz1.id
        sess.save()

        url = f"/business/crm/customers/{self.cust1.id}/documents/{self.doc1.id}/download/"
        resp = client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
        self.assertIn('attachment', resp['Content-Disposition'])

    def test_cross_tenant_access_blocked(self):
        """User from a different business receives 404."""
        client = Client()
        client.force_login(self.owner2)
        sess = client.session
        sess['current_business_id'] = self.biz2.id
        sess.save()

        url = f"/business/crm/customers/{self.cust1.id}/documents/{self.doc1.id}/download/"
        resp = client.get(url)
        self.assertEqual(resp.status_code, 404)

    def test_anonymous_user_redirected(self):
        """Unauthenticated user is redirected to login."""
        client = Client()
        url = f"/business/crm/customers/{self.cust1.id}/documents/{self.doc1.id}/download/"
        resp = client.get(url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login/', resp.url)


class CeleryAndAutomationHardeningTests(TestCase):
    """Verifies Celery reminder resilience, monthly targets reporting, and signal dispatches."""

    def setUp(self):
        self.biz, self.owner = _setup_test_business('celery_test@test.com', 'Celery Biz')
        self.cust = Customer.objects.create(
            business=self.biz, full_name='Celery Cust', phone_number='+8801700000070'
        )

    def test_followup_reminder_resilience(self):
        """Corrupted/inactive assigned user in a followup does not crash the entire batch."""
        inactive_user = User.objects.create_user(
            email='inactive@test.com', password='Password123!', is_active=False
        )
        FollowUp.objects.create(
            business=self.biz, customer=self.cust, assigned_to=inactive_user,
            scheduled_date=date.today(), status=FollowUp.Status.PENDING,
            title='Followup Inactive'
        )
        active_fu = FollowUp.objects.create(
            business=self.biz, customer=self.cust, assigned_to=self.owner,
            scheduled_date=date.today(), status=FollowUp.Status.PENDING,
            title='Followup Active'
        )

        res = send_followup_reminders()
        self.assertEqual(res['reminders_sent'], 1)
        active_fu.refresh_from_db()
        self.assertTrue(active_fu.reminder_sent)

    def test_generate_monthly_targets_report_task(self):
        """Task computes employee sales achievements and generates in-app notifications."""
        target = SalesTarget.objects.create(
            business=self.biz, employee=self.owner, period=SalesTarget.Period.MONTHLY,
            year=date.today().year, month=date.today().month,
            target_amount=Decimal('1000.00'), achieved_amount=Decimal('0.00')
        )
        sale = Sale.objects.create(
            business=self.biz, customer=self.cust, salesperson=self.owner,
            sale_number='TGT-SAL-01', sale_date=date.today(),
            total_amount=Decimal('750.00'), status=Sale.Status.COMPLETED
        )

        result = generate_monthly_targets_report(business_id=self.biz.id)
        self.assertGreaterEqual(result['targets_updated'], 1)

        target.refresh_from_db()
        self.assertEqual(target.achieved_amount, Decimal('750.00'))
        self.assertEqual(target.achievement_percentage, Decimal('75.00'))

    @patch('apps.crm.signals._dispatch_crm_event')
    def test_customer_created_signal_dispatches_event(self, mock_dispatch):
        """Creating customer schedules CUSTOMER_CREATED event dispatch."""
        with self.captureOnCommitCallbacks(execute=True):
            c = Customer.objects.create(
                business=self.biz, full_name='New Automated Customer', phone_number='+8801700000088'
            )
        mock_dispatch.assert_called_with(
            self.biz.id, 'CUSTOMER_CREATED',
            {
                'customer_id': c.id,
                'customer_name': 'New Automated Customer',
                'email': '',
                'phone': '+8801700000088',
                'company_name': '',
                'business_id': self.biz.id,
            }
        )

    @patch('apps.crm.signals._dispatch_crm_event')
    def test_lead_stage_changed_signal_dispatches_event(self, mock_dispatch):
        """Changing lead stage dispatches LEAD_STAGE_CHANGED event."""
        stage1 = PipelineStage.objects.create(business=self.biz, name='New', sort_order=1)
        stage2 = PipelineStage.objects.create(business=self.biz, name='Contacted', sort_order=2)

        lead = Lead.objects.create(
            business=self.biz, title='Test Lead', stage=stage1, phone_number='+8801700000099'
        )
        mock_dispatch.reset_mock()

        with self.captureOnCommitCallbacks(execute=True):
            lead.stage = stage2
            lead.save()

        mock_dispatch.assert_called_with(
            self.biz.id, 'LEAD_STAGE_CHANGED',
            {
                'lead_id': lead.id,
                'lead_name': 'Test Lead',
                'previous_stage_id': stage1.id,
                'stage_id': stage2.id,
                'stage': 'Contacted',
                'business_id': self.biz.id,
            }
        )

    @patch('apps.crm.signals._dispatch_crm_event')
    def test_sale_completed_signal_dispatches_event(self, mock_dispatch):
        """Completing a sale dispatches SALE_COMPLETED event."""
        sale = Sale.objects.create(
            business=self.biz, customer=self.cust, sale_number='COMP-01',
            sale_date=date.today(), total_amount=Decimal('500.00'), status=Sale.Status.PENDING
        )
        mock_dispatch.reset_mock()

        with self.captureOnCommitCallbacks(execute=True):
            sale.status = Sale.Status.COMPLETED
            sale.save()

        mock_dispatch.assert_called_with(
            self.biz.id, 'SALE_COMPLETED',
            {
                'sale_id': sale.id,
                'sale_number': 'COMP-01',
                'customer_id': self.cust.id,
                'total_amount': '500.00',
                'status': 'COMPLETED',
                'business_id': self.biz.id,
            }
        )
