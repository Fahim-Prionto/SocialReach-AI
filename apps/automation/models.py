"""
Automation & Workflow Builder Models for SocialReach AI.
Provides multi-tenant data structures for visual workflows, nodes, connections,
executions, execution steps, trigger events, scheduled continuations, and tenant automation limits.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)


class Workflow(models.Model):
    """
    Defines an automated customer engagement or business workflow.
    Each workflow belongs strictly to a tenant (Business).
    """

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        ACTIVE = 'ACTIVE', _('Active')
        PAUSED = 'PAUSED', _('Paused')
        ARCHIVED = 'ARCHIVED', _('Archived')

    class TriggerType(models.TextChoices):
        # Messaging Triggers
        NEW_MESSAGE = 'trigger.new_message', _('New Inbound Message')
        WHATSAPP_MESSAGE = 'trigger.whatsapp_message', _('New WhatsApp Message')
        MESSENGER_MESSAGE = 'trigger.messenger_message', _('New Messenger Message')
        INSTAGRAM_MESSAGE = 'trigger.instagram_message', _('New Instagram Message')
        KEYWORD_DETECTED = 'trigger.keyword_detected', _('Keyword Detected')
        # AI Triggers
        INTENT_DETECTED = 'trigger.intent_detected', _('Customer Intent Detected')
        SENTIMENT_DETECTED = 'trigger.sentiment_detected', _('Customer Sentiment Detected')
        # CRM / Lifecycle Triggers
        CONTACT_CREATED = 'trigger.contact_created', _('New Contact Created')
        LEAD_CREATED = 'trigger.lead_created', _('New Lead Created')
        CONVERSATION_ASSIGNED = 'trigger.conversation_assigned', _('Conversation Assigned')
        STATUS_CHANGED = 'trigger.status_changed', _('Conversation Status Changed')
        # Campaign Triggers
        CAMPAIGN_STARTED = 'trigger.campaign_started', _('Campaign Started')
        CAMPAIGN_COMPLETED = 'trigger.campaign_completed', _('Campaign Completed')
        CAMPAIGN_RECIPIENT_DELIVERED = 'trigger.campaign_delivered', _('Campaign Message Delivered')
        CAMPAIGN_RECIPIENT_FAILED = 'trigger.campaign_failed', _('Campaign Message Failed')
        CAMPAIGN_REPLY_RECEIVED = 'trigger.campaign_reply', _('Campaign Reply Received')
        CAMPAIGN_OPT_OUT = 'trigger.campaign_opt_out', _('Campaign Opt-Out')
        # Content Studio Triggers
        CONTENT_CREATED = 'trigger.content_created', _('Content Created')
        CONTENT_SUBMITTED = 'trigger.content_submitted', _('Content Submitted for Approval')
        CONTENT_APPROVED = 'trigger.content_approved', _('Content Approved')
        CONTENT_REJECTED = 'trigger.content_rejected', _('Content Rejected')
        CONTENT_SCHEDULED = 'trigger.content_scheduled', _('Content Scheduled')
        CONTENT_PUBLISHED = 'trigger.content_published', _('Content Published')
        CONTENT_FAILED = 'trigger.content_failed', _('Content Publishing Failed')
        CONTENT_CANCELLED = 'trigger.content_cancelled', _('Content Cancelled')
        # System Triggers
        SCHEDULED = 'trigger.scheduled', _('Scheduled Trigger')
        MANUAL = 'trigger.manual', _('Manual Trigger')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='workflows',
        verbose_name=_('business'),
        db_index=True,
    )
    name = models.CharField(_('workflow name'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    trigger_type = models.CharField(
        _('primary trigger type'),
        max_length=100,
        choices=TriggerType.choices,
        default=TriggerType.NEW_MESSAGE,
        db_index=True,
    )
    workflow_definition = models.JSONField(
        _('workflow graph definition'),
        default=dict,
        blank=True,
        help_text=_('JSON schema containing nodes array, connections array, and viewport metadata.'),
    )
    version = models.PositiveIntegerField(_('version'), default=1)
    is_template = models.BooleanField(_('is template'), default=False, db_index=True)
    template_category = models.CharField(_('template category'), max_length=100, blank=True)
    execution_count = models.PositiveIntegerField(_('execution count'), default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_workflows',
        verbose_name=_('created by'),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_workflows',
        verbose_name=_('updated by'),
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)
    activated_at = models.DateTimeField(_('activated at'), null=True, blank=True)

    class Meta:
        verbose_name = _('workflow')
        verbose_name_plural = _('workflows')
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'trigger_type']),
            models.Index(fields=['business', 'is_template']),
            models.Index(fields=['business', 'created_at']),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.business.name}) [{self.get_status_display()}]"

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    def activate(self) -> None:
        self.status = self.Status.ACTIVE
        self.activated_at = timezone.now()
        self.save(update_fields=['status', 'activated_at', 'updated_at'])

    def pause(self) -> None:
        self.status = self.Status.PAUSED
        self.save(update_fields=['status', 'updated_at'])
        # Cancel any pending schedules when workflow is paused
        self.schedules.filter(status=WorkflowSchedule.Status.PENDING).update(
            status=WorkflowSchedule.Status.CANCELLED
        )
        self.executions.filter(status=WorkflowExecution.Status.WAITING).update(
            status=WorkflowExecution.Status.CANCELLED,
            error_summary="Execution cancelled because parent workflow was paused.",
            completed_at=timezone.now(),
        )

    def create_version_snapshot(self, user=None, summary: str = "") -> WorkflowVersion:
        """
        Creates an immutable snapshot of the current workflow definition.
        """
        snapshot = WorkflowVersion.objects.create(
            workflow=self,
            version_number=self.version,
            workflow_definition=self.workflow_definition or {},
            change_summary=summary or f"Version {self.version} snapshot",
            created_by=user,
        )
        return snapshot

    def sync_nodes_and_connections_from_definition(self) -> None:
        """
        Populates or refreshes relational WorkflowNode and WorkflowConnection records
        from the parsed workflow_definition JSON.
        """
        definition = self.workflow_definition or {}
        nodes_data = definition.get('nodes', [])
        connections_data = definition.get('connections', [])

        # Clean existing relational children
        self.nodes.all().delete()
        self.connections.all().delete()

        # Re-create nodes
        nodes_to_create = []
        for n in nodes_data:
            pos = n.get('position', {})
            nodes_to_create.append(WorkflowNode(
                workflow=self,
                node_id=str(n.get('id', '')),
                node_type=str(n.get('type', '')),
                node_name=str(n.get('name') or n.get('data', {}).get('label') or n.get('type', '')),
                configuration=n.get('config') or n.get('data', {}),
                position_x=float(pos.get('x', 0.0)),
                position_y=float(pos.get('y', 0.0)),
            ))
        if nodes_to_create:
            WorkflowNode.objects.bulk_create(nodes_to_create)

        # Re-create connections
        conn_to_create = []
        for c in connections_data:
            conn_to_create.append(WorkflowConnection(
                workflow=self,
                source_node_id=str(c.get('source', '')),
                source_output=str(c.get('source_output') or c.get('sourceHandle') or 'default'),
                target_node_id=str(c.get('target', '')),
            ))
        if conn_to_create:
            WorkflowConnection.objects.bulk_create(conn_to_create)


class WorkflowVersion(models.Model):
    """
    Immutable snapshot of a workflow definition graph for reproducible executions.
    """
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.CASCADE,
        related_name='versions',
        verbose_name=_('workflow'),
        db_index=True,
    )
    version_number = models.PositiveIntegerField(_('version number'))
    workflow_definition = models.JSONField(_('frozen definition snapshot'), default=dict)
    change_summary = models.CharField(_('change summary'), max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_workflow_versions',
        verbose_name=_('created by'),
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('workflow version')
        verbose_name_plural = _('workflow versions')
        ordering = ['-version_number']
        constraints = [
            models.UniqueConstraint(fields=['workflow', 'version_number'], name='unique_workflow_version')
        ]

    def __str__(self) -> str:
        return f"{self.workflow.name} v{self.version_number}"


class WorkflowNode(models.Model):
    """
    Relational representation of an individual node in a workflow graph.
    """
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.CASCADE,
        related_name='nodes',
        verbose_name=_('workflow'),
    )
    node_id = models.CharField(_('node ID'), max_length=100, db_index=True)
    node_type = models.CharField(_('node type'), max_length=100, db_index=True)
    node_name = models.CharField(_('node name'), max_length=255)
    configuration = models.JSONField(_('configuration'), default=dict, blank=True)
    position_x = models.FloatField(_('position X'), default=0.0)
    position_y = models.FloatField(_('position Y'), default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('workflow node')
        verbose_name_plural = _('workflow nodes')
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['workflow', 'node_id'], name='unique_workflow_node_id')
        ]

    def __str__(self) -> str:
        return f"{self.node_name} ({self.node_type}) in {self.workflow.name}"


class WorkflowConnection(models.Model):
    """
    Directed edge between two WorkflowNodes.
    """
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.CASCADE,
        related_name='connections',
        verbose_name=_('workflow'),
    )
    source_node_id = models.CharField(_('source node ID'), max_length=100)
    source_output = models.CharField(_('source output port'), max_length=100, default='default')
    target_node_id = models.CharField(_('target node ID'), max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('workflow connection')
        verbose_name_plural = _('workflow connections')
        indexes = [
            models.Index(fields=['workflow', 'source_node_id']),
            models.Index(fields=['workflow', 'target_node_id']),
        ]

    def __str__(self) -> str:
        return f"{self.source_node_id}[{self.source_output}] -> {self.target_node_id}"


class WorkflowExecution(models.Model):
    """
    An execution run of a workflow triggered by an event.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        RUNNING = 'RUNNING', _('Running')
        WAITING = 'WAITING', _('Waiting / Delayed')
        COMPLETED = 'COMPLETED', _('Completed')
        FAILED = 'FAILED', _('Failed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='workflow_executions',
        verbose_name=_('business'),
        db_index=True,
    )
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.CASCADE,
        related_name='executions',
        verbose_name=_('workflow'),
        db_index=True,
    )
    workflow_version = models.PositiveIntegerField(_('workflow version at execution'), default=1)
    workflow_version_snapshot = models.JSONField(
        _('workflow version snapshot'),
        default=dict,
        blank=True,
        help_text=_('Frozen copy of workflow_definition executed by this run.'),
    )
    cancelled_at = models.DateTimeField(_('cancelled at'), null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cancelled_workflow_executions',
        verbose_name=_('cancelled by'),
    )
    conversation = models.ForeignKey(
        'unified_inbox.Conversation',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='workflow_executions',
        verbose_name=_('conversation'),
    )
    contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='workflow_executions',
        verbose_name=_('contact'),
    )
    channel = models.CharField(_('channel'), max_length=50, blank=True)
    trigger_event_id = models.CharField(_('trigger event ID'), max_length=255, blank=True, db_index=True)
    status = models.CharField(
        _('execution status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    current_node_id = models.CharField(_('current node ID'), max_length=100, blank=True)
    execution_context = models.JSONField(
        _('execution variables context'),
        default=dict,
        blank=True,
        help_text=_('State variables, extracted intent, search citations, etc.'),
    )
    started_at = models.DateTimeField(_('started at'), auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(_('completed at'), null=True, blank=True)
    error_summary = models.TextField(_('error summary'), blank=True)
    retry_count = models.PositiveIntegerField(_('retry count'), default=0)
    idempotency_key = models.CharField(
        _('idempotency key'),
        max_length=255,
        blank=True,
        null=True,
        unique=True,
        db_index=True,
    )

    class Meta:
        verbose_name = _('workflow execution')
        verbose_name_plural = _('workflow executions')
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'workflow', 'status']),
            models.Index(fields=['business', 'started_at']),
        ]

    def __str__(self) -> str:
        return f"Execution #{self.pk} for '{self.workflow.name}' [{self.get_status_display()}]"

    @property
    def duration_seconds(self) -> float:
        if self.completed_at and self.started_at:
            return round((self.completed_at - self.started_at).total_seconds(), 2)
        return 0.0


class WorkflowExecutionStep(models.Model):
    """
    Detailed step execution record for auditability, debugging, and visualization.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        RUNNING = 'RUNNING', _('Running')
        COMPLETED = 'COMPLETED', _('Completed')
        FAILED = 'FAILED', _('Failed')
        SKIPPED = 'SKIPPED', _('Skipped')

    execution = models.ForeignKey(
        WorkflowExecution,
        on_delete=models.CASCADE,
        related_name='steps',
        verbose_name=_('execution'),
    )
    node_id = models.CharField(_('node ID'), max_length=100)
    node_type = models.CharField(_('node type'), max_length=100)
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    input_summary = models.JSONField(_('input summary'), default=dict, blank=True)
    output_summary = models.JSONField(_('output summary'), default=dict, blank=True)
    started_at = models.DateTimeField(_('started at'), auto_now_add=True)
    completed_at = models.DateTimeField(_('completed at'), null=True, blank=True)
    duration_ms = models.PositiveIntegerField(_('duration in ms'), default=0)
    error_message = models.TextField(_('error message'), blank=True)

    class Meta:
        verbose_name = _('execution step')
        verbose_name_plural = _('execution steps')
        ordering = ['id']
        indexes = [
            models.Index(fields=['execution', 'status']),
        ]

    def __str__(self) -> str:
        return f"Step {self.node_id} ({self.node_type}) [{self.status}]"


class WorkflowTriggerEvent(models.Model):
    """
    Incoming event log used to trigger workflows idempotently.
    """
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='automation_events',
        verbose_name=_('business'),
        db_index=True,
    )
    event_type = models.CharField(_('event type'), max_length=100, db_index=True)
    external_event_id = models.CharField(_('external event ID'), max_length=255, blank=True, db_index=True)
    source_channel = models.CharField(_('source channel'), max_length=50, blank=True)
    payload = models.JSONField(_('sanitized event payload'), default=dict, blank=True)
    processed = models.BooleanField(_('is processed'), default=False, db_index=True)
    received_at = models.DateTimeField(_('received at'), auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(_('processed at'), null=True, blank=True)

    class Meta:
        verbose_name = _('trigger event')
        verbose_name_plural = _('trigger events')
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['business', 'processed', 'received_at']),
        ]

    def __str__(self) -> str:
        return f"{self.event_type} ({self.source_channel}) for {self.business.name}"


class WorkflowSchedule(models.Model):
    """
    Tracks delayed executions and continuations safely stored in PostgreSQL.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        PROCESSED = 'PROCESSED', _('Processed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='automation_schedules',
        verbose_name=_('business'),
        db_index=True,
    )
    workflow = models.ForeignKey(
        Workflow,
        on_delete=models.CASCADE,
        related_name='schedules',
        verbose_name=_('workflow'),
    )
    execution = models.ForeignKey(
        WorkflowExecution,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='schedules',
        verbose_name=_('execution'),
    )
    resume_node_id = models.CharField(_('resume node ID'), max_length=100, blank=True)
    scheduled_for = models.DateTimeField(_('scheduled continuation time'), db_index=True)
    status = models.CharField(
        _('schedule status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    locked_at = models.DateTimeField(_('locked at'), null=True, blank=True, db_index=True)
    locked_by = models.CharField(_('locked by worker ID'), max_length=255, blank=True)
    retry_count = models.PositiveIntegerField(_('retry count'), default=0)
    max_retries = models.PositiveIntegerField(_('max retries'), default=3)
    last_error = models.TextField(_('last error message'), blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('workflow schedule')
        verbose_name_plural = _('workflow schedules')
        ordering = ['scheduled_for']
        indexes = [
            models.Index(fields=['business', 'status', 'scheduled_for']),
        ]

    def __str__(self) -> str:
        return f"Schedule for Workflow #{self.workflow_id} at {self.scheduled_for}"


class AutomationSettings(models.Model):
    """
    Per-business automation configuration and quota settings.
    """
    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='automation_settings',
        verbose_name=_('business'),
    )
    automation_enabled = models.BooleanField(_('automation enabled'), default=True)
    max_active_workflows = models.PositiveIntegerField(_('max active workflows'), default=10)
    max_monthly_executions = models.PositiveIntegerField(_('max monthly executions'), default=5000)
    max_concurrent_executions = models.PositiveIntegerField(_('max concurrent executions'), default=5)
    default_execution_timeout = models.PositiveIntegerField(
        _('execution timeout in seconds'), default=30
    )
    enforce_24h_window = models.BooleanField(
        _('enforce 24-hour customer care window'),
        default=True,
        help_text=_('Block outbound automated messages if customer message is older than 24 hours.'),
    )
    honor_opt_out_keywords = models.BooleanField(
        _('honor opt-out STOP keywords'),
        default=True,
        help_text=_('Automatically halt automation if customer texts STOP or UNSUBSCRIBE.'),
    )
    log_retention_days = models.PositiveIntegerField(
        _('execution log retention days'),
        default=30,
        help_text=_('Number of days to keep historical execution logs before pruning.'),
    )
    max_execution_timeout_seconds = models.PositiveIntegerField(
        _('maximum execution timeout seconds'),
        default=300,
        help_text=_('Timeout after which a RUNNING execution is treated as stalled/crashed.'),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('automation settings')
        verbose_name_plural = _('automation settings')

    def __str__(self) -> str:
        return f"AutomationSettings for {self.business.name}"

    @classmethod
    def get_for_business(cls, business) -> AutomationSettings:
        settings_obj, _ = cls.objects.get_or_create(business=business)
        return settings_obj
