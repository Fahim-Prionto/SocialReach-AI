"""Comprehensive tests for Step 14: Super Admin Platform Management & SaaS Operations."""
from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.audit_logs.models import PlatformAuditLog
from apps.businesses.models import Business, BusinessMembership
from apps.subscriptions.models import BusinessSubscription, PlanPrice, SubscriptionPlan
from apps.superadmin.models import PlatformSettings, SupportAccessSession
from apps.superadmin.services import PlatformAuditService, PlatformOperationsService


class Step14SuperAdminTests(TestCase):
    def setUp(self):
        self.superadmin = User.objects.create_user(
            email='sa14@test.com', password='Password123!', role=User.Role.SUPER_ADMIN, is_superuser=True, is_staff=True
        )
        self.owner = User.objects.create_user(email='own14@test.com', password='Password123!', role=User.Role.BUSINESS_ADMIN)
        self.biz = Business.objects.create(name='Ops Biz', owner=self.owner, status=Business.Status.APPROVED, is_active=True)
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE)

        plan = SubscriptionPlan.objects.create(name='Pro', slug='pro14', plan_type=SubscriptionPlan.PlanType.PROFESSIONAL)
        price = PlanPrice.objects.create(plan=plan, currency='USD', billing_interval=PlanPrice.BillingInterval.YEARLY, amount=Decimal('1200.00'))
        BusinessSubscription.objects.create(business=self.biz, plan=plan, price=price, status=BusinessSubscription.Status.ACTIVE, billing_interval=PlanPrice.BillingInterval.YEARLY)

    def test_mrr_arr_and_system_health(self):
        metrics = PlatformOperationsService.get_overview_metrics()
        self.assertEqual(metrics['active_subscriptions'], 1)
        self.assertEqual(metrics['mrr'], Decimal('100.00'))
        self.assertEqual(metrics['arr'], Decimal('1200.00'))

        health = PlatformOperationsService.get_system_health()
        self.assertTrue(health['postgresql']['ok'])

    def test_user_self_lockout_protection_and_secret_redaction(self):
        with self.assertRaises(ValidationError):
            PlatformOperationsService.deactivate_user(admin_user=self.superadmin, target_user=self.superadmin, reason='oops')

        PlatformOperationsService.deactivate_user(admin_user=self.superadmin, target_user=self.owner, reason='Policy violation')
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.is_active)

        PlatformOperationsService.reactivate_user(admin_user=self.superadmin, target_user=self.owner, reason='Cleared')
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)

        log = PlatformAuditService.log(
            actor=self.superadmin,
            action='SECRET_TEST',
            new_value={'api_key': 'sk-12345', 'display_name': 'Safe'},
        )
        self.assertEqual(log.new_value['api_key'], '[REDACTED]')
        self.assertEqual(log.new_value['display_name'], 'Safe')

    def test_controlled_support_access_and_rbac_views(self):
        # Non-superadmin blocked (403)
        self.client.force_login(self.owner)
        for url_name in (
            'superadmin_dashboard',
            'superadmin_users',
            'superadmin_integrations',
            'superadmin_system_health',
            'superadmin_audit_logs',
            'superadmin_settings',
        ):
            self.assertEqual(self.client.get(reverse(url_name)).status_code, 403)

        # Super Admin can render all pages and export CSV
        self.client.force_login(self.superadmin)
        for url_name in (
            'superadmin_dashboard',
            'superadmin_users',
            'superadmin_integrations',
            'superadmin_system_health',
            'superadmin_audit_logs',
            'superadmin_settings',
        ):
            self.assertEqual(self.client.get(reverse(url_name)).status_code, 200)

        csv_resp = self.client.get(reverse('superadmin_reports_export') + '?type=subscriptions')
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b'Ops Biz', csv_resp.content)

        # Support access requires explicit reason
        with self.assertRaises(ValidationError):
            PlatformOperationsService.start_support_session(admin_user=self.superadmin, business=self.biz, reason='')

        sess = PlatformOperationsService.start_support_session(admin_user=self.superadmin, business=self.biz, reason='Ticket #42')
        self.assertTrue(sess.is_active)
        self.assertTrue(sess.read_only)
        PlatformOperationsService.end_support_session(session=sess, admin_user=self.superadmin)
        sess.refresh_from_db()
        self.assertFalse(sess.is_active)
        self.assertTrue(PlatformAuditLog.objects.filter(action='SUPPORT_ACCESS_STARTED').exists())

    def test_public_landing_page_and_superadmin_control(self):
        # Super Admin updates landing hero title via settings
        self.client.force_login(self.superadmin)
        r_post = self.client.post(reverse('superadmin_settings'), {
            'platform_name': 'SocialReach AI',
            'default_ai_model': 'gpt-4o-mini',
            'allow_public_registration': '1',
            'require_business_approval': '1',
            'landing_hero_badge': 'Launch Badge',
            'landing_hero_title': 'Custom SuperAdmin Hero Title',
            'landing_hero_subtitle': 'Managed from Super Admin',
            'landing_cta_text': 'Join Now',
            'landing_show_pricing': '1',
        })
        self.assertEqual(r_post.status_code, 302)

        # Unauthenticated visitor sees landing page + public subscription plan
        self.client.logout()
        r_home = self.client.get(reverse('home'))
        self.assertEqual(r_home.status_code, 200)
        self.assertContains(r_home, 'Custom SuperAdmin Hero Title')
        self.assertContains(r_home, 'Pro')
        self.assertContains(r_home, '1200.00 USD')

        r_pricing = self.client.get(reverse('public_pricing'))
        self.assertEqual(r_pricing.status_code, 200)

    def test_platform_ai_pool_failover_token_limits_and_health_check(self):
        from unittest.mock import patch
        from cryptography.fernet import Fernet
        from django.test import override_settings
        from apps.ai_assistant.models import BusinessAISettings
        from apps.ai_assistant.providers.base import AICompletionResult
        from apps.ai_assistant.providers.openai_provider import OpenAIProviderError
        from apps.ai_assistant.services.ai_engine import AIEngine
        from apps.superadmin.models import PlatformAIProvider

        with override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode(), OPENAI_API_KEY=''):
            self.client.force_login(self.superadmin)
            # Create two providers via Super Admin UI (no .env OPENAI_API_KEY)
            self.client.post(reverse('superadmin_ai_provider_create'), {
                'name': 'Primary GPT',
                'provider': 'OPENAI',
                'model_name': 'gpt-4o-mini',
                'api_key': 'sk-primary-secret-1111',
                'priority': '1',
                'token_limit': '500',
            })
            self.client.post(reverse('superadmin_ai_provider_create'), {
                'name': 'Backup Gemini',
                'provider': 'GEMINI_COMPAT',
                'model_name': 'gemini-2.0-flash',
                'api_key': 'sk-backup-secret-2222',
                'priority': '2',
                'token_limit': '100',
            })

            p1 = PlatformAIProvider.objects.get(name='Primary GPT')
            p2 = PlatformAIProvider.objects.get(name='Backup Gemini')
            self.assertNotEqual(p1.api_key_encrypted, 'sk-primary-secret-1111')

            # Business with no custom key automatically gets FailoverPlatformAIProvider
            ai_settings = BusinessAISettings.get_for_business(self.biz)
            router = AIEngine.get_provider_for_business(ai_settings)

            # Simulate Primary failing with RATE_LIMIT -> auto-switches to Backup
            with patch('apps.ai_assistant.providers.openai_provider.OpenAIProvider.generate_reply') as mock_gen:
                mock_gen.side_effect = [
                    OpenAIProviderError('Rate limit exceeded', category='RATE_LIMIT'),
                    AICompletionResult(content='Hello from backup!', total_tokens=100, model='gemini-2.0-flash', latency_ms=42),
                ]
                res = router.generate_reply('sys', [], 'hi')
                self.assertEqual(res.content, 'Hello from backup!')

            p1.refresh_from_db()
            p2.refresh_from_db()
            self.assertEqual(p1.health_status, PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED)
            self.assertEqual(p2.tokens_used, 100)
            # p2 hit its 100 token_limit, so it also auto-transitions to QUOTA_EXCEEDED
            self.assertEqual(p2.health_status, PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED)

            # Reset p2 and run live health check action
            self.client.post(reverse('superadmin_ai_provider_action', args=[p2.id]), {'action': 'RESET_USAGE'})
            with patch('apps.ai_assistant.providers.openai_provider.OpenAIProvider.generate_reply') as mock_hc:
                mock_hc.return_value = AICompletionResult(content='OK', total_tokens=5, model='gemini-2.0-flash', latency_ms=20)
                self.client.post(reverse('superadmin_ai_provider_action', args=[p2.id]), {'action': 'CHECK_HEALTH'})
            p2.refresh_from_db()
            self.assertEqual(p2.health_status, PlatformAIProvider.HealthStatus.HEALTHY)
            self.assertEqual(p2.tokens_used, 5)

            # Content Studio AIContentStudioService also routes through PlatformAIProvider automatically
            from apps.content_studio.services.ai_content_service import AIContentStudioService
            with patch('apps.ai_assistant.providers.openai_provider.OpenAIProvider.generate_reply') as mock_cs:
                mock_cs.return_value = AICompletionResult(
                    content='CAPTION:\nSpring offer!\nCTA:\nShop now\nHASHTAGS:\n#Sale',
                    total_tokens=20,
                    model='gemini-2.0-flash',
                )
                cs_res = AIContentStudioService.generate_caption(business=self.biz, prompt='Spring sale', user=self.owner)
                self.assertTrue(cs_res['success'])
                self.assertEqual(cs_res['caption'], 'Spring offer!')

    def test_key_only_auto_detection_and_autofill_guard(self):
        from cryptography.fernet import Fernet
        from django.test import override_settings
        from apps.superadmin.models import PlatformAIProvider

        with override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            self.client.force_login(self.superadmin)
            # Only api_key submitted for Gemini (no name, no provider, no model, no priority)
            self.client.post(reverse('superadmin_ai_provider_create'), {
                'api_key': 'AIzaSyDummyGeminiKeyValue123456',
                'provider': 'AUTO',
            })
            # OpenAI key with Chrome-autofilled space-containing model_name ('Gemini API Key')
            self.client.post(reverse('superadmin_ai_provider_create'), {
                'api_key': 'sk-proj-DummyOpenAIKeyValue123456',
                'provider': 'AUTO',
                'model_name': 'Gemini API Key',
            })
            # Groq key with blank fields
            self.client.post(reverse('superadmin_ai_provider_create'), {
                'api_key': 'gsk_DummyGroqKeyValue123456',
            })

            gemini = PlatformAIProvider.objects.get(provider='GEMINI_COMPAT')
            openai_entry = PlatformAIProvider.objects.get(provider='OPENAI')
            groq = PlatformAIProvider.objects.get(provider='GROQ')

            self.assertEqual(gemini.model_name, 'gemini-2.5-flash')
            self.assertIn('generativelanguage.googleapis.com', gemini.base_url)
            self.assertEqual(gemini.priority, 1)

            self.assertEqual(openai_entry.model_name, 'gpt-4o-mini')
            self.assertEqual(openai_entry.priority, 2)

            self.assertEqual(groq.model_name, 'llama-3.3-70b-versatile')
            self.assertEqual(groq.priority, 3)
