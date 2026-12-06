"""Comprehensive tests for Step 13: Subscription, Billing & SaaS Plan Management."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.integrations.models import ChannelConnection
from apps.integrations.subscription_limits import check_channel_limit
from apps.subscriptions.models import (
    BusinessSubscription,
    Coupon,
    PaymentTransaction,
    PlanFeature,
    PlanPrice,
    SubscriptionAuditLog,
    SubscriptionInvoice,
    SubscriptionPlan,
    SubscriptionUsage,
)
from apps.subscriptions.services import (
    SubscriptionEntitlementService,
    SubscriptionInvoiceService,
    SubscriptionLifecycleService,
)


class Step13SubscriptionTests(TestCase):
    def setUp(self):
        self.superadmin = User.objects.create_user(
            email='sa13@test.com', password='Password123!', role=User.Role.SUPER_ADMIN, is_superuser=True, is_staff=True
        )
        self.owner_a = User.objects.create_user(email='own_a13@test.com', password='Password123!', role=User.Role.BUSINESS_ADMIN)
        self.agent_a = User.objects.create_user(email='agt_a13@test.com', password='Password123!', role=User.Role.TEAM_MEMBER)
        self.owner_b = User.objects.create_user(email='own_b13@test.com', password='Password123!', role=User.Role.BUSINESS_ADMIN)

        self.biz_a = Business.objects.create(name='Sub Biz A', owner=self.owner_a, status=Business.Status.APPROVED, is_active=True)
        self.biz_b = Business.objects.create(name='Sub Biz B', owner=self.owner_b, status=Business.Status.APPROVED, is_active=True)

        BusinessMembership.objects.create(business=self.biz_a, user=self.owner_a, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE)
        BusinessMembership.objects.create(business=self.biz_a, user=self.agent_a, role=BusinessMembership.Role.CUSTOMER_SUPPORT, status=BusinessMembership.Status.ACTIVE)
        BusinessMembership.objects.create(business=self.biz_b, user=self.owner_b, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE)

        self.starter = SubscriptionPlan.objects.create(name='Starter', slug='starter', plan_type=SubscriptionPlan.PlanType.STARTER, trial_days=14)
        self.pro = SubscriptionPlan.objects.create(name='Professional', slug='pro', plan_type=SubscriptionPlan.PlanType.PROFESSIONAL, trial_days=0)

        PlanFeature.objects.create(plan=self.starter, feature_key='whatsapp_connections', feature_type=PlanFeature.FeatureType.NUMERIC_QUOTA, is_enabled=True, limit_value=1)
        PlanFeature.objects.create(plan=self.starter, feature_key='monthly_ai_calls', feature_type=PlanFeature.FeatureType.MONTHLY_USAGE, is_enabled=True, limit_value=5)
        PlanFeature.objects.create(plan=self.starter, feature_key='analytics_advanced', feature_type=PlanFeature.FeatureType.BOOLEAN, is_enabled=False)

        PlanFeature.objects.create(plan=self.pro, feature_key='whatsapp_connections', feature_type=PlanFeature.FeatureType.NUMERIC_QUOTA, is_enabled=True, limit_value=5)
        PlanFeature.objects.create(plan=self.pro, feature_key='monthly_ai_calls', feature_type=PlanFeature.FeatureType.MONTHLY_USAGE, is_enabled=True, limit_value=100)
        PlanFeature.objects.create(plan=self.pro, feature_key='analytics_advanced', feature_type=PlanFeature.FeatureType.BOOLEAN, is_enabled=True)

        self.starter_price = PlanPrice.objects.create(plan=self.starter, currency='USD', billing_interval=PlanPrice.BillingInterval.MONTHLY, amount=Decimal('29.00'), tax_rate_percent=Decimal('10.00'))
        self.pro_price = PlanPrice.objects.create(plan=self.pro, currency='USD', billing_interval=PlanPrice.BillingInterval.MONTHLY, amount=Decimal('79.00'))

    def test_manual_payment_does_not_auto_activate_and_admin_approval_activates(self):
        coupon = Coupon.objects.create(code='SAVE10', discount_type=Coupon.DiscountType.PERCENT, discount_value=Decimal('10.00'))
        res = SubscriptionLifecycleService.initiate_checkout(
            business=self.biz_a,
            plan=self.starter,
            price=self.starter_price,
            provider='MANUAL',
            coupon_code='SAVE10',
            actor=self.owner_a,
            external_reference='BANK-REF-100',
        )
        self.assertFalse(res['activated'])
        sub = res['subscription']
        inv = res['invoice']
        tx = res['transaction']

        # Must remain PENDING_PAYMENT until Super Admin verifies
        self.assertEqual(sub.status, BusinessSubscription.Status.PENDING_PAYMENT)
        self.assertEqual(tx.status, PaymentTransaction.Status.PENDING_VERIFICATION)
        # 29.00 - 10% (2.90) = 26.10 + 10% tax (2.61) = 28.71
        self.assertEqual(inv.total_amount, Decimal('28.71'))

        # Non-superuser cannot approve
        with self.assertRaises(ValidationError):
            SubscriptionLifecycleService.approve_manual_payment(transaction_obj=tx, admin_user=self.owner_a)

        # Super Admin approves
        SubscriptionLifecycleService.approve_manual_payment(transaction_obj=tx, admin_user=self.superadmin, notes='Bank cleared')
        sub.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(sub.status, BusinessSubscription.Status.ACTIVE)
        self.assertEqual(inv.status, SubscriptionInvoice.Status.PAID)

        # Changing price later must NOT rewrite historical invoice snapshot
        self.starter_price.amount = Decimal('99.00')
        self.starter_price.save()
        inv.refresh_from_db()
        self.assertEqual(inv.total_amount, Decimal('28.71'))

        # PDF renders cleanly
        pdf = SubscriptionInvoiceService.render_invoice_pdf(inv)
        self.assertTrue(pdf.startswith(b'%PDF'))

    @override_settings(STRIPE_SECRET_KEY='sk_test_mock', STRIPE_WEBHOOK_SECRET='whsec_test_secret')
    def test_webhook_signature_validation_and_idempotency(self):
        sub = BusinessSubscription.objects.create(
            business=self.biz_a, plan=self.starter, price=self.starter_price, status=BusinessSubscription.Status.PENDING_PAYMENT
        )
        inv = SubscriptionInvoiceService.create_invoice(subscription=sub, price=self.starter_price)
        tx = PaymentTransaction.objects.create(
            business=self.biz_a, subscription=sub, invoice=inv, provider='STRIPE',
            transaction_reference='TX-STRIPE-1', amount=inv.total_amount, currency='USD', status=PaymentTransaction.Status.PENDING,
            raw_metadata={'target_plan_id': self.pro.id, 'target_price_id': self.pro_price.id},
        )
        payload = {'id': 'evt_123', 'data': {'object': {'client_reference_id': 'TX-STRIPE-1'}}}
        raw = json.dumps(payload).encode('utf-8')

        # Invalid signature rejected (403)
        r_bad = self.client.post(
            reverse('subscription_webhook', args=['STRIPE']),
            data=raw, content_type='application/json', HTTP_STRIPE_SIGNATURE='t=123,v1=bad',
        )
        self.assertEqual(r_bad.status_code, 403)

        # Valid signature activates subscription
        ts = str(int(time.time()))
        sig = hmac.new(b'whsec_test_secret', f"{ts}.{raw.decode()}".encode(), hashlib.sha256).hexdigest()
        r_ok = self.client.post(
            reverse('subscription_webhook', args=['STRIPE']),
            data=raw, content_type='application/json', HTTP_STRIPE_SIGNATURE=f"t={ts},v1={sig}",
        )
        self.assertEqual(r_ok.status_code, 200)
        sub.refresh_from_db()
        self.assertEqual(sub.status, BusinessSubscription.Status.ACTIVE)
        self.assertEqual(sub.plan_id, self.pro.id)

        # Duplicate webhook event ignored idempotently
        r_dup = self.client.post(
            reverse('subscription_webhook', args=['STRIPE']),
            data=raw, content_type='application/json', HTTP_STRIPE_SIGNATURE=f"t={ts},v1={sig}",
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(r_dup.json()['status'], 'duplicate_ignored')

    def test_entitlements_channel_limit_and_idempotent_usage_metering(self):
        SubscriptionLifecycleService.start_trial(business=self.biz_a, plan=self.starter, days=14, actor=self.owner_a)

        # Boolean feature blocked on Starter
        feat = SubscriptionEntitlementService.check_entitlement(self.biz_a, 'analytics_advanced')
        self.assertFalse(feat.allowed)

        # WhatsApp connection limit = 1 on Starter
        ChannelConnection.objects.create(business=self.biz_a, channel_type='WHATSAPP', external_account_id='wa1', display_name='WA 1', status=ChannelConnection.Status.CONNECTED)
        ok, reason = check_channel_limit(self.biz_a, 'WHATSAPP')
        self.assertFalse(ok)
        self.assertIn('Quota exceeded', reason)

        # Idempotent usage consumption (same key counted once)
        SubscriptionEntitlementService.consume_usage(business=self.biz_a, feature_key='monthly_ai_calls', quantity=3, idempotency_key='ai-msg-1', source_module='ai_assistant')
        SubscriptionEntitlementService.consume_usage(business=self.biz_a, feature_key='monthly_ai_calls', quantity=3, idempotency_key='ai-msg-1', source_module='ai_assistant')
        usage = SubscriptionUsage.objects.get(business=self.biz_a, feature_key='monthly_ai_calls')
        self.assertEqual(usage.quantity_used, 3)

        # Exceeding quota raises ValidationError
        with self.assertRaises(ValidationError):
            SubscriptionEntitlementService.consume_usage(business=self.biz_a, feature_key='monthly_ai_calls', quantity=3, idempotency_key='ai-msg-2', source_module='ai_assistant')

    def test_downgrade_renewal_grace_period_and_cross_tenant_isolation(self):
        sub = BusinessSubscription.objects.create(
            business=self.biz_a, plan=self.pro, price=self.pro_price, status=BusinessSubscription.Status.ACTIVE,
            current_period_start=timezone.now() - timedelta(days=31),
            current_period_end=timezone.now() - timedelta(days=1),
        )
        SubscriptionLifecycleService.schedule_downgrade(business=self.biz_a, new_plan=self.starter, actor=self.owner_a)
        res = SubscriptionLifecycleService.process_renewals_and_expirations()
        self.assertEqual(res['downgrades_applied'], 1)
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.starter.id)

        # Grace period & expiration
        sub.current_period_end = timezone.now() - timedelta(days=1)
        sub.save(update_fields=['current_period_end'])
        SubscriptionLifecycleService.process_renewals_and_expirations()
        sub.refresh_from_db()
        self.assertEqual(sub.status, BusinessSubscription.Status.PAST_DUE)

        sub.grace_period_ends_at = timezone.now() - timedelta(hours=1)
        sub.save(update_fields=['grace_period_ends_at'])
        SubscriptionLifecycleService.process_renewals_and_expirations()
        sub.refresh_from_db()
        self.assertEqual(sub.status, BusinessSubscription.Status.EXPIRED)

        # Cross-tenant invoice PDF blocked (404) & team member blocked (403)
        inv = SubscriptionInvoiceService.create_invoice(subscription=sub, price=self.starter_price)
        self.client.force_login(self.owner_b)
        self.assertEqual(self.client.get(reverse('subscription_invoice_pdf', args=[inv.id])).status_code, 404)
        self.client.force_login(self.agent_a)
        self.assertEqual(self.client.get(reverse('subscription_overview')).status_code, 403)

        # Business owner & Super Admin UI render
        self.client.force_login(self.owner_a)
        self.assertEqual(self.client.get(reverse('subscription_overview')).status_code, 200)
        self.assertEqual(self.client.get(reverse('subscription_plans')).status_code, 200)
        self.client.force_login(self.superadmin)
        self.assertEqual(self.client.get(reverse('superadmin_billing')).status_code, 200)
        self.assertTrue(SubscriptionAuditLog.objects.filter(business=self.biz_a).exists())

    def test_superadmin_create_plan_shows_in_billing_table_and_landing(self):
        self.client.force_login(self.superadmin)
        resp = self.client.post(reverse('superadmin_plan_create'), {
            'name': 'Growth Plan',
            'description': 'Built for scaling teams',
            'plan_type': 'PROFESSIONAL',
            'currency': 'USD',
            'monthly_price': '49.00',
            'yearly_price': '490.00',
            'trial_days': '7',
            'is_public': '1',
        })
        self.assertEqual(resp.status_code, 302)

        billing_page = self.client.get(reverse('superadmin_billing'))
        self.assertEqual(billing_page.status_code, 200)
        self.assertContains(billing_page, 'Growth Plan')
        self.assertContains(billing_page, '49.00 USD')
        self.assertContains(billing_page, '490.00 USD')

        plan = SubscriptionPlan.objects.get(name='Growth Plan')
        self.client.post(reverse('superadmin_plan_feature_save', args=[plan.id]), {
            'feature_key': 'monthly_ai_calls',
            'label': 'Monthly AI Calls',
            'limit_value': '5000',
            'is_enabled': '1',
        })
        landing = self.client.get(reverse('public_pricing'))
        self.assertContains(landing, 'Growth Plan')
        self.assertContains(landing, 'Monthly AI Calls')
        self.assertContains(landing, '5000')
