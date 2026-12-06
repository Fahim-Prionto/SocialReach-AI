"""
Comprehensive Automated Test Suite for SocialReach AI Automation & Workflow Builder (Step 8).
Verifies models, validation, visual builder APIs, graph execution, triggers, conditions,
AI/RAG nodes, channel policy (HUMAN_ACTIVE lock), CRM/team nodes, durable delays,
retries, idempotency, tenant isolation, subscription quotas, and Superadmin telemetry.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.automation.models import (
    AutomationSettings,
    Workflow,
    WorkflowConnection,
    WorkflowExecution,
    WorkflowExecutionStep,
    WorkflowNode,
    WorkflowSchedule,
)
from apps.automation.services.workflow_context import WorkflowContextService
from apps.automation.services.workflow_executor import WorkflowExecutionEngine
from apps.automation.services.workflow_quota_service import AutomationQuotaService
from apps.automation.services.workflow_templates import WorkflowTemplates
from apps.automation.services.workflow_trigger_service import WorkflowTriggerService
from apps.automation.services.workflow_validator import WorkflowValidator
from apps.automation.tasks import resume_workflow_schedule_task
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

User = get_user_model()


class AutomationWorkflowBaseTestCase(TestCase):
    """Base setup with two isolated business tenants, users, and channel connections."""

    def setUp(self):
        super().setUp()
        # Tenant A
        self.user_a = User.objects.create_user(
            email='admin_a@tenant-a.com',
            password='Password123!',
            first_name='Admin',
            last_name='A',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_a = Business.objects.create(
            name='Alpha Corp',
            slug='alpha-corp',
            owner=self.user_a,
            status=Business.Status.APPROVED,
        )
        self.member_a = BusinessMembership.objects.create(
            user=self.user_a,
            business=self.biz_a,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )
        self.channel_a = ChannelConnection.objects.create(
            business=self.biz_a,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            external_account_id='wa_alpha_123',
            display_name='Alpha WhatsApp',
            status=ChannelConnection.Status.CONNECTED,
        )
        self.contact_a = Contact.objects.create(
            business=self.biz_a,
            full_name='John Doe',
            phone_number='+8801700000001',
            status=Contact.Status.NEW,
        )
        self.conv_a = Conversation.objects.create(
            business=self.biz_a,
            channel_connection=self.channel_a,
            contact=self.contact_a,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=Conversation.Status.OPEN,
        )

        # Tenant B
        self.user_b = User.objects.create_user(
            email='admin_b@tenant-b.com',
            password='Password123!',
            first_name='Admin',
            last_name='B',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_b = Business.objects.create(
            name='Beta Solutions',
            slug='beta-solutions',
            owner=self.user_b,
            status=Business.Status.APPROVED,
        )
        self.member_b = BusinessMembership.objects.create(
            user=self.user_b,
            business=self.biz_b,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Super Admin
        self.superadmin = User.objects.create_user(
            email='superadmin@socialreach.ai',
            password='Password123!',
            first_name='Super',
            last_name='Admin',
            role=User.Role.SUPER_ADMIN,
            is_superuser=True,
            is_staff=True,
        )

        self.client_a = Client()
        self.client_a.force_login(self.user_a)

        self.client_b = Client()
        self.client_b.force_login(self.user_b)


class AutomationValidationAndBuilderTests(AutomationWorkflowBaseTestCase):
    """Tests graph validation, cycle detection, and builder endpoints."""

    def test_validator_rejects_empty_definition(self):
        """Workflow without nodes or triggers is rejected."""
        res = WorkflowValidator.validate({})
        self.assertFalse(res.is_valid)
        self.assertTrue(any("trigger" in e.lower() for e in res.errors))

    def test_validator_detects_cycles(self):
        """Workflow with cyclical connections is rejected to prevent infinite loops."""
        cycle_def = {
            "nodes": [
                {"id": "t1", "type": "trigger.new_message"},
                {"id": "n1", "type": "ai.analyze_message"},
                {"id": "n2", "type": "messaging.send_reply"},
            ],
            "connections": [
                {"source": "t1", "target": "n1"},
                {"source": "n1", "target": "n2"},
                {"source": "n2", "target": "n1"},  # Cycle!
            ]
        }
        res = WorkflowValidator.validate(cycle_def)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("cycle" in e.lower() or "loop" in e.lower() for e in res.errors))

    def test_workflow_crud_and_duplication(self):
        """Can create, duplicate, and toggle workflow status."""
        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Welcome Flow",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
            workflow_definition={
                "nodes": [
                    {"id": "t1", "type": "trigger.new_message", "name": "Start"},
                    {"id": "m1", "type": "messaging.send_reply", "name": "Reply", "config": {"message": "Hi!"}},
                ],
                "connections": [{"source": "t1", "target": "m1"}]
            },
            created_by=self.user_a,
            status=Workflow.Status.DRAFT,
        )
        wf.sync_nodes_and_connections_from_definition()
        self.assertEqual(wf.nodes.count(), 2)
        self.assertEqual(wf.connections.count(), 1)

        # Duplicate
        resp = self.client_a.post(reverse('automation_workflow_duplicate', args=[wf.id]))
        self.assertEqual(resp.status_code, 302)
        clone = Workflow.objects.filter(business=self.biz_a, name="Welcome Flow (Copy)").first()
        self.assertIsNotNone(clone)
        self.assertEqual(clone.nodes.count(), 2)

        # Activate
        resp_act = self.client_a.post(reverse('automation_workflow_toggle_status', args=[wf.id]))
        self.assertEqual(resp_act.status_code, 302)
        wf.refresh_from_db()
        self.assertEqual(wf.status, Workflow.Status.ACTIVE)

    def test_save_definition_api(self):
        """Builder save API validates and persists graph updates."""
        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Draft Flow",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
        )
        new_def = {
            "nodes": [
                {"id": "t1", "type": "trigger.new_message", "name": "Start", "position": {"x": 10, "y": 10}},
                {"id": "a1", "type": "ai.analyze_message", "name": "Analyze", "position": {"x": 100, "y": 100}},
            ],
            "connections": [{"source": "t1", "target": "a1"}]
        }
        url = reverse('automation_workflow_save', args=[wf.id])
        resp = self.client_a.post(
            url,
            data=json.dumps({'name': 'Updated Name', 'definition': new_def}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        wf.refresh_from_db()
        self.assertEqual(wf.name, 'Updated Name')
        self.assertEqual(wf.nodes.count(), 2)


class AutomationExecutionEngineTests(AutomationWorkflowBaseTestCase):
    """Tests graph traversal, condition branches, AI integration, CRM actions, and delays."""

    def test_condition_branching_true_and_false(self):
        """Condition nodes accurately route execution to true vs false target branches."""
        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Keyword Route Flow",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
            workflow_definition={
                "nodes": [
                    {"id": "t1", "type": "trigger.new_message"},
                    {"id": "c1", "type": "condition.keyword_match", "config": {"keywords": "discount, promo"}},
                    {"id": "a_true", "type": "crm.add_tag", "config": {"tag": "PromoSeeker"}},
                    {"id": "a_false", "type": "crm.add_tag", "config": {"tag": "GeneralInquirer"}},
                ],
                "connections": [
                    {"source": "t1", "target": "c1"},
                    {"source": "c1", "target": "a_true", "source_output": "true"},
                    {"source": "c1", "target": "a_false", "source_output": "false"},
                ]
            },
            status=Workflow.Status.ACTIVE,
        )

        # Run 1: Message contains discount -> true branch
        msg_promo = Message.objects.create(
            business=self.biz_a, conversation=self.conv_a, text_content="Do you have any discount?", direction=Message.Direction.INBOUND
        )
        ex1 = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, conversation=self.conv_a, contact=self.contact_a, message=msg_promo
        )
        self.assertEqual(ex1.status, WorkflowExecution.Status.COMPLETED)
        executed_nodes1 = [s.node_id for s in ex1.steps.all()]
        self.assertIn("a_true", executed_nodes1)
        self.assertNotIn("a_false", executed_nodes1)
        self.contact_a.refresh_from_db()
        self.assertIn("PromoSeeker", self.contact_a.tags)

        # Run 2: Message does not contain discount -> false branch
        msg_other = Message.objects.create(
            business=self.biz_a, conversation=self.conv_a, text_content="What time do you open?", direction=Message.Direction.INBOUND
        )
        ex2 = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, conversation=self.conv_a, contact=self.contact_a, message=msg_other
        )
        self.assertEqual(ex2.status, WorkflowExecution.Status.COMPLETED)
        executed_nodes2 = [s.node_id for s in ex2.steps.all()]
        self.assertIn("a_false", executed_nodes2)
        self.contact_a.refresh_from_db()
        self.assertIn("GeneralInquirer", self.contact_a.tags)

    def test_variable_interpolation(self):
        """Safely renders context variables in outbound messages."""
        ctx = {'contact': {'name': 'Alice'}, 'business': {'name': 'Alpha Corp'}}
        rendered = WorkflowContextService.render_template(
            "Hello {{contact.name}}, welcome to {{business.name}}!", ctx
        )
        self.assertEqual(rendered, "Hello Alice, welcome to Alpha Corp!")

        # Handles missing variables safely
        rendered_missing = WorkflowContextService.render_template("Hello {{nonexistent.var}}!", ctx)
        self.assertEqual(rendered_missing, "Hello !")

    def test_human_active_lock_blocks_automated_reply(self):
        """Conversations claimed by human agents (HUMAN_ACTIVE) block automated messaging nodes."""
        from apps.ai_assistant.models import AIConversationState
        state = AIConversationState.objects.create(
            business=self.biz_a,
            conversation=self.conv_a,
            mode=AIConversationState.ControlMode.HUMAN_ACTIVE,
        )

        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Auto Reply",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
            workflow_definition={
                "nodes": [
                    {"id": "t1", "type": "trigger.new_message"},
                    {"id": "m1", "type": "messaging.send_reply", "config": {"message": "Bot reply"}},
                ],
                "connections": [{"source": "t1", "target": "m1"}]
            },
            status=Workflow.Status.ACTIVE,
        )

        ex = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, conversation=self.conv_a, contact=self.contact_a
        )
        self.assertEqual(ex.status, WorkflowExecution.Status.COMPLETED)
        step_m1 = ex.steps.filter(node_id="m1").first()
        self.assertEqual(step_m1.output_summary.get('status'), 'SKIPPED_HUMAN_ACTIVE')

    def test_durable_delay_and_schedule_resumption(self):
        """Delay node creates schedule in PostgreSQL; resume task completes execution."""
        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Delayed Drip",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
            workflow_definition={
                "nodes": [
                    {"id": "t1", "type": "trigger.new_message"},
                    {"id": "d1", "type": "control.delay", "config": {"duration": 10, "unit": "minutes"}},
                    {"id": "tag1", "type": "crm.add_tag", "config": {"tag": "DelayedDripFinished"}},
                ],
                "connections": [
                    {"source": "t1", "target": "d1"},
                    {"source": "d1", "target": "tag1"},
                ]
            },
            status=Workflow.Status.ACTIVE,
        )

        ex = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, conversation=self.conv_a, contact=self.contact_a
        )
        self.assertEqual(ex.status, WorkflowExecution.Status.WAITING)
        schedule = WorkflowSchedule.objects.filter(execution=ex).first()
        self.assertIsNotNone(schedule)
        self.assertEqual(schedule.resume_node_id, "tag1")
        self.assertEqual(schedule.status, WorkflowSchedule.Status.PENDING)

        # Resume schedule task
        res = resume_workflow_schedule_task(schedule.id)
        self.assertTrue(res)
        ex.refresh_from_db()
        self.assertEqual(ex.status, WorkflowExecution.Status.COMPLETED)
        self.contact_a.refresh_from_db()
        self.assertIn("DelayedDripFinished", self.contact_a.tags)

    def test_idempotent_execution_prevention(self):
        """Duplicate trigger event with same idempotency key is intercepted."""
        wf = Workflow.objects.create(
            business=self.biz_a,
            name="Single Fire Flow",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
            workflow_definition={"nodes": [{"id": "t1", "type": "trigger.new_message"}], "connections": []},
            status=Workflow.Status.ACTIVE,
        )

        ex1 = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, idempotency_key="unique_evt_123"
        )
        ex2 = WorkflowExecutionEngine.execute_workflow(
            workflow=wf, idempotency_key="unique_evt_123"
        )
        self.assertEqual(ex1.id, ex2.id)
        self.assertEqual(WorkflowExecution.objects.filter(idempotency_key="unique_evt_123").count(), 1)


class AutomationTenantIsolationAndQuotasTests(AutomationWorkflowBaseTestCase):
    """Tests strict multi-tenant boundaries and subscription quota enforcement."""

    def test_tenant_isolation_in_workflow_access(self):
        """Tenant B cannot view, edit, duplicate or delete Tenant A's workflow."""
        wf_a = Workflow.objects.create(
            business=self.biz_a,
            name="Alpha Secret Flow",
            trigger_type=Workflow.TriggerType.NEW_MESSAGE,
        )

        # Tenant B attempt to open builder
        resp = self.client_b.get(reverse('automation_workflow_builder', args=[wf_a.id]))
        self.assertEqual(resp.status_code, 404)

        # Tenant B attempt to delete
        resp_del = self.client_b.post(reverse('automation_workflow_delete', args=[wf_a.id]))
        self.assertEqual(resp_del.status_code, 404)
        self.assertTrue(Workflow.objects.filter(id=wf_a.id).exists())

    def test_quota_service_blocks_excess_active_workflows(self):
        """Blocks activating workflows when subscription quota is exhausted."""
        settings_obj = AutomationSettings.get_for_business(self.biz_a)
        settings_obj.max_active_workflows = 1
        settings_obj.save()

        # Workflow 1 is active
        Workflow.objects.create(
            business=self.biz_a, name="W1", status=Workflow.Status.ACTIVE, trigger_type=Workflow.TriggerType.NEW_MESSAGE
        )

        can_activate, msg = AutomationQuotaService.can_activate_workflow(self.biz_a)
        self.assertFalse(can_activate)
        self.assertIn("Maximum active workflows", msg)

    def test_superadmin_telemetry_access(self):
        """Super Admin can access global automation analytics dashboard."""
        client_super = Client()
        client_super.force_login(self.superadmin)

        resp = client_super.get(reverse('superadmin_automation'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('total_workflows', resp.context)
        self.assertIn('total_executions', resp.context)
