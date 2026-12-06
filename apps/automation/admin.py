from django.contrib import admin
from apps.automation.models import (
    Workflow,
    WorkflowVersion,
    WorkflowNode,
    WorkflowConnection,
    WorkflowExecution,
    WorkflowExecutionStep,
    WorkflowTriggerEvent,
    WorkflowSchedule,
    AutomationSettings,
)


@admin.register(Workflow)
class WorkflowAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'status', 'trigger_type', 'version', 'execution_count', 'is_template', 'created_at')
    list_filter = ('status', 'trigger_type', 'is_template')
    search_fields = ('name', 'business__name', 'description')
    readonly_fields = ('created_at', 'updated_at', 'activated_at', 'execution_count')


@admin.register(WorkflowVersion)
class WorkflowVersionAdmin(admin.ModelAdmin):
    list_display = ('workflow', 'version_number', 'change_summary', 'created_by', 'created_at')
    list_filter = ('version_number',)
    search_fields = ('workflow__name', 'change_summary')
    readonly_fields = ('created_at',)


@admin.register(WorkflowNode)
class WorkflowNodeAdmin(admin.ModelAdmin):
    list_display = ('node_name', 'workflow', 'node_id', 'node_type', 'position_x', 'position_y')
    list_filter = ('node_type',)
    search_fields = ('node_name', 'node_id', 'workflow__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(WorkflowConnection)
class WorkflowConnectionAdmin(admin.ModelAdmin):
    list_display = ('id', 'workflow', 'source_node_id', 'source_output', 'target_node_id', 'created_at')
    search_fields = ('workflow__name', 'source_node_id', 'target_node_id')
    readonly_fields = ('created_at',)


@admin.register(WorkflowExecution)
class WorkflowExecutionAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'workflow', 'channel', 'status', 'started_at', 'completed_at', 'retry_count')
    list_filter = ('status', 'channel')
    search_fields = ('business__name', 'workflow__name', 'error_summary', 'idempotency_key')
    readonly_fields = ('started_at', 'completed_at', 'cancelled_at')


@admin.register(WorkflowExecutionStep)
class WorkflowExecutionStepAdmin(admin.ModelAdmin):
    list_display = ('id', 'execution', 'node_id', 'node_type', 'status', 'duration_ms', 'started_at')
    list_filter = ('node_type', 'status')
    search_fields = ('node_id', 'error_message')
    readonly_fields = ('started_at', 'completed_at')


@admin.register(WorkflowTriggerEvent)
class WorkflowTriggerEventAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'event_type', 'source_channel', 'processed', 'received_at', 'processed_at')
    list_filter = ('event_type', 'source_channel', 'processed')
    search_fields = ('business__name', 'external_event_id')
    readonly_fields = ('received_at', 'processed_at')


@admin.register(WorkflowSchedule)
class WorkflowScheduleAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'workflow', 'resume_node_id', 'status', 'scheduled_for', 'retry_count')
    list_filter = ('status',)
    search_fields = ('business__name', 'workflow__name', 'last_error')
    readonly_fields = ('created_at', 'locked_at')


@admin.register(AutomationSettings)
class AutomationSettingsAdmin(admin.ModelAdmin):
    list_display = ('business', 'automation_enabled', 'max_active_workflows', 'max_monthly_executions', 'max_concurrent_executions', 'enforce_24h_window', 'honor_opt_out_keywords')
    list_filter = ('automation_enabled', 'enforce_24h_window', 'honor_opt_out_keywords')
    search_fields = ('business__name',)
    readonly_fields = ('updated_at',)
