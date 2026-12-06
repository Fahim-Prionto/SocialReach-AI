"""Comprehensive tests for Step 12: Advanced Analytics & Business Intelligence."""
from __future__ import annotations

import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.ai_assistant.models import AIConversationState, AIFeedback, AIUsageLog
from apps.analytics.models import AnalyticsAuditLog, AnalyticsDailySnapshot, AnalyticsExportJob, CustomReport
from apps.analytics.services import (
    AnalyticsExportService,
    BusinessIntelligenceService,
    CustomReportService,
    resolve_date_window,
)
from apps.analytics.tasks import compute_daily_analytics_snapshots_task
from apps.automation.models import Workflow, WorkflowExecution
from apps.businesses.models import Business, BusinessMembership
from apps.campaigns.models import Campaign, CampaignRecipient
from apps.contacts.models import Contact
from apps.crm.models import Customer, Lead, Payment, PaymentReversal, Sale
from apps.unified_inbox.models import Conversation, Message


class Step12AnalyticsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_media = tempfile.mkdtemp(prefix='analytics_test_')
        cls._override = override_settings(MEDIA_ROOT=cls._temp_media, CELERY_TASK_ALWAYS_EAGER=True)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._temp_media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        self.owner_a = User.objects.create_user(email='owner_a@bi.test', password='Password123!', role=User.Role.BUSINESS_ADMIN)
        self.agent_a = User.objects.create_user(email='agent_a@bi.test', password='Password123!', role=User.Role.TEAM_MEMBER)
        self.owner_b = User.objects.create_user(email='owner_b@bi.test', password='Password123!', role=User.Role.BUSINESS_ADMIN)

        self.biz_a = Business.objects.create(name='BI Biz A', owner=self.owner_a, status=Business.Status.APPROVED, is_active=True, timezone='Asia/Dhaka')
        self.biz_b = Business.objects.create(name='BI Biz B', owner=self.owner_b, status=Business.Status.APPROVED, is_active=True, timezone='UTC')

        BusinessMembership.objects.create(business=self.biz_a, user=self.owner_a, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE)
        BusinessMembership.objects.create(business=self.biz_a, user=self.agent_a, role=BusinessMembership.Role.CUSTOMER_SUPPORT, status=BusinessMembership.Status.ACTIVE)
        BusinessMembership.objects.create(business=self.biz_b, user=self.owner_b, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE)

    def test_crm_revenue_and_payment_reversals(self):
        cust = Customer.objects.create(business=self.biz_a, full_name='Alice', phone_number='+8801711000001')
        lead = Lead.objects.create(business=self.biz_a, title='Deal 1', customer=cust, assigned_to=self.agent_a, is_converted=True)
        sale = Sale.objects.create(
            business=self.biz_a,
            sale_number='S-001',
            customer=cust,
            lead=lead,
            salesperson=self.owner_a,
            subtotal=Decimal('1000.00'),
            total_amount=Decimal('1000.00'),
            paid_amount=Decimal('600.00'),
            due_amount=Decimal('400.00'),
            status=Sale.Status.PROCESSING,
        )
        pay = Payment.objects.create(
            business=self.biz_a,
            payment_number='P-001',
            customer=cust,
            sale=sale,
            amount=Decimal('600.00'),
        )
        PaymentReversal.objects.create(
            business=self.biz_a,
            payment=pay,
            sale=sale,
            amount=Decimal('150.00'),
            reason='Partial refund',
            reversed_by=self.owner_a,
        )
        # Cancelled sale must be excluded
        Sale.objects.create(
            business=self.biz_a,
            sale_number='S-CANC',
            customer=cust,
            subtotal=Decimal('500.00'),
            total_amount=Decimal('500.00'),
            status=Sale.Status.CANCELLED,
        )

        window = resolve_date_window(self.biz_a, preset='last_30_days')
        crm = BusinessIntelligenceService.get_crm_analytics(self.biz_a, window, use_cache=False)
        self.assertEqual(crm['total_sales_count'], 1)
        self.assertEqual(crm['booked_sales'], Decimal('1000.00'))
        self.assertEqual(crm['collected_cash'], Decimal('600.00'))
        self.assertEqual(crm['refunds_reversals'], Decimal('150.00'))
        self.assertEqual(crm['net_collected'], Decimal('450.00'))
        self.assertEqual(crm['outstanding_receivables'], Decimal('400.00'))
        self.assertEqual(crm['converted_leads'], 1)

        # Tenant B must see 0
        crm_b = BusinessIntelligenceService.get_crm_analytics(self.biz_b, resolve_date_window(self.biz_b), use_cache=False)
        self.assertEqual(crm_b['booked_sales'], Decimal('0.00'))

    def test_inbox_response_time_and_ai_classification(self):
        contact = Contact.objects.create(business=self.biz_a, full_name='Bob', phone='+8801711000002')
        c1 = Conversation.objects.create(business=self.biz_a, contact=contact, channel_type='WHATSAPP', status=Conversation.Status.RESOLVED)
        c2 = Conversation.objects.create(business=self.biz_a, contact=contact, channel_type='FACEBOOK', status=Conversation.Status.OPEN)

        now = timezone.now()
        m1 = Message.objects.create(business=self.biz_a, conversation=c1, sender_type=Message.SenderType.CONTACT, direction=Message.Direction.INBOUND, text_content='Hi')
        Message.objects.filter(pk=m1.pk).update(created_at=now - timedelta(minutes=10))
        m2 = Message.objects.create(business=self.biz_a, conversation=c1, sender_type=Message.SenderType.SYSTEM, direction=Message.Direction.OUTBOUND, text_content='Hello!')
        Message.objects.filter(pk=m2.pk).update(created_at=now - timedelta(minutes=4))

        # c2 has inbound only (unresponded)
        Message.objects.create(business=self.biz_a, conversation=c2, sender_type=Message.SenderType.CONTACT, direction=Message.Direction.INBOUND, text_content='Anyone?')

        AIConversationState.objects.create(business=self.biz_a, conversation=c1, mode=AIConversationState.ControlMode.AI_ACTIVE)
        AIUsageLog.objects.create(business=self.biz_a, conversation=c1, action_type=AIUsageLog.ActionType.AUTO_REPLY, model='gpt-4o-mini', total_tokens=120, cost_usd=Decimal('0.001200'), success=True)
        AIFeedback.objects.create(business=self.biz_a, conversation=c1, rating=AIFeedback.Rating.HELPFUL)

        window = resolve_date_window(self.biz_a, preset='last_30_days')
        inbox = BusinessIntelligenceService.get_inbox_analytics(self.biz_a, window, use_cache=False)
        self.assertEqual(inbox['total_conversations'], 2)
        self.assertEqual(inbox['responded_conversations_count'], 1)
        self.assertEqual(inbox['unresponded_conversations_count'], 1)
        self.assertAlmostEqual(inbox['avg_first_response_minutes'], 6.0, places=1)

        ai = BusinessIntelligenceService.get_ai_analytics(self.biz_a, window, use_cache=False)
        self.assertEqual(ai['ai_handled_conversations'], 1)
        self.assertEqual(ai['human_handled_conversations'], 1)
        self.assertEqual(ai['feedback_helpful'], 1)

    def test_campaign_and_automation_metrics(self):
        camp = Campaign.objects.create(business=self.biz_a, name='Spring Promo', status=Campaign.Status.COMPLETED)
        CampaignRecipient.objects.create(business=self.biz_a, campaign=camp, destination='+1001', status=CampaignRecipient.Status.SENT)
        CampaignRecipient.objects.create(business=self.biz_a, campaign=camp, destination='+1002', status=CampaignRecipient.Status.DELIVERED)
        CampaignRecipient.objects.create(business=self.biz_a, campaign=camp, destination='+1003', status=CampaignRecipient.Status.READ)
        CampaignRecipient.objects.create(business=self.biz_a, campaign=camp, destination='+1004', status=CampaignRecipient.Status.SKIPPED, exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT)

        wf = Workflow.objects.create(business=self.biz_a, name='Auto Greet', status=Workflow.Status.ACTIVE)
        WorkflowExecution.objects.create(business=self.biz_a, workflow=wf, status=WorkflowExecution.Status.COMPLETED, completed_at=timezone.now())
        WorkflowExecution.objects.create(business=self.biz_a, workflow=wf, status=WorkflowExecution.Status.FAILED, error_summary='Timeout')

        window = resolve_date_window(self.biz_a, preset='last_30_days')
        camp_stats = BusinessIntelligenceService.get_campaign_analytics(self.biz_a, window, use_cache=False)
        self.assertEqual(camp_stats['accepted_messages'], 3)
        self.assertEqual(camp_stats['delivered_messages'], 2)
        self.assertEqual(camp_stats['read_messages'], 1)
        self.assertEqual(camp_stats['opt_outs'], 1)

        auto_stats = BusinessIntelligenceService.get_automation_analytics(self.biz_a, window, use_cache=False)
        self.assertEqual(auto_stats['total_executions'], 2)
        self.assertEqual(auto_stats['successful_executions'], 1)
        self.assertEqual(auto_stats['failed_executions'], 1)

    def test_custom_report_allowlist_and_tenant_isolation(self):
        with self.assertRaises(ValidationError):
            CustomReportService.validate_config(
                data_source='CRM_SALES',
                selected_metrics=['DROP TABLE auth_user;'],
            )
        with self.assertRaises(ValidationError):
            CustomReportService.validate_config(
                data_source='SQL_RAW',
                selected_metrics=['booked_sales'],
            )

        rep = CustomReport.objects.create(
            business=self.biz_a,
            name='Sales Summary',
            data_source=CustomReport.DataSource.CRM_SALES,
            selected_metrics=['booked_sales', 'net_collected'],
            created_by=self.owner_a,
        )
        res = CustomReportService.execute_report(rep, actor=self.owner_a)
        self.assertEqual(len(res['rows']), 2)

        # Business B cannot access Business A's custom report
        self.client.force_login(self.owner_b)
        r_cross = self.client.get(reverse('analytics_custom_report_run', args=[rep.id]))
        self.assertEqual(r_cross.status_code, 404)

    def test_exports_csv_xlsx_pdf_permissions_and_expiry(self):
        # Support agent cannot export
        self.client.force_login(self.agent_a)
        r_forbid = self.client.post(reverse('analytics_export_create'), {'module': 'overview', 'export_format': 'CSV'})
        self.assertEqual(r_forbid.status_code, 403)

        # Owner can export CSV, XLSX, PDF
        for fmt in ('CSV', 'XLSX', 'PDF'):
            job = AnalyticsExportService.create_and_run_export(
                business=self.biz_a,
                requested_by=self.owner_a,
                module='overview',
                export_format=fmt,
                filters={'preset': 'last_30_days'},
            )
            self.assertEqual(job.status, AnalyticsExportJob.Status.COMPLETED)
            self.assertGreater(job.row_count, 0)

        # Cross-tenant download returns 404
        self.client.force_login(self.owner_b)
        r_cross = self.client.get(reverse('analytics_export_download', args=[job.download_token]))
        self.assertEqual(r_cross.status_code, 404)

        # Expired link returns 403
        self.client.force_login(self.owner_a)
        job.expires_at = timezone.now() - timedelta(minutes=1)
        job.save(update_fields=['expires_at'])
        r_exp = self.client.get(reverse('analytics_export_download', args=[job.download_token]))
        self.assertEqual(r_exp.status_code, 403)
        self.assertTrue(AnalyticsAuditLog.objects.filter(business=self.biz_a, action=AnalyticsAuditLog.Action.EXPORT_REQUESTED).exists())

    def test_all_bi_views_render_and_daily_snapshot_task(self):
        self.client.force_login(self.owner_a)
        for url_name in (
            'business_analytics',
            'analytics_customers',
            'analytics_inbox',
            'analytics_ai',
            'analytics_campaigns',
            'analytics_crm',
            'analytics_automation',
            'analytics_social',
            'analytics_team',
            'analytics_custom_reports',
            'analytics_exports',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Failed rendering {url_name}")

        snap_res = compute_daily_analytics_snapshots_task(business_id=self.biz_a.id)
        self.assertEqual(snap_res['snapshots_computed'], 1)
        self.assertEqual(AnalyticsDailySnapshot.objects.filter(business=self.biz_a).count(), 1)
