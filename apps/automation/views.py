"""
Views and API Endpoints for SocialReach AI Automation & Workflow Builder.
Handles Dashboard, Workflow CRUD, Visual Canvas, Template Instantiation,
Execution Telemetry, Retries, and Business Automation Settings.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.automation.models import (
    AutomationSettings,
    Workflow,
    WorkflowConnection,
    WorkflowExecution,
    WorkflowExecutionStep,
    WorkflowNode,
    WorkflowSchedule,
)
from apps.automation.services.workflow_templates import WorkflowTemplates
from apps.automation.services.workflow_validator import SUPPORTED_NODE_TYPES, WorkflowValidator
from apps.businesses.models import BusinessMembership
from apps.integrations.models import ChannelConnection

logger = logging.getLogger(__name__)


def _is_admin(user, business) -> bool:
    """Helper to check if user has admin privileges in the current business."""
    if user.is_superuser or user.role == 'SUPER_ADMIN':
        return True
    membership = BusinessMembership.objects.filter(
        business=business, user=user, status=BusinessMembership.Status.ACTIVE
    ).first()
    return bool(membership and membership.role in [
        BusinessMembership.Role.BUSINESS_ADMIN,
        BusinessMembership.Role.MANAGER,
    ])


# ── 1. Automation Dashboard ──────────────────────────────────────────────────────────

@login_required
@business_access_required
def automation_dashboard_view(request: HttpRequest) -> HttpResponse:
    """
    Renders the primary Automation Dashboard with real-time database metrics,
    channel statistics, recent workflows, and failed execution diagnostics.
    """
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    # Workflows metrics
    workflows_qs = Workflow.objects.filter(business=business, is_template=False)
    total_workflows = workflows_qs.count()
    active_workflows = workflows_qs.filter(status=Workflow.Status.ACTIVE).count()
    paused_workflows = workflows_qs.filter(status=Workflow.Status.PAUSED).count()
    draft_workflows = workflows_qs.filter(status=Workflow.Status.DRAFT).count()

    # Executions metrics
    executions_qs = WorkflowExecution.objects.filter(business=business)
    total_executions = executions_qs.count()
    completed_executions = executions_qs.filter(status=WorkflowExecution.Status.COMPLETED).count()
    failed_executions = executions_qs.filter(status=WorkflowExecution.Status.FAILED).count()
    running_executions = executions_qs.filter(status=WorkflowExecution.Status.RUNNING).count()
    waiting_executions = executions_qs.filter(status=WorkflowExecution.Status.WAITING).count()

    success_rate = round((completed_executions / total_executions * 100), 1) if total_executions > 0 else 100.0

    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    executions_today = executions_qs.filter(started_at__gte=today_start).count()

    # Channel-wise breakdown
    channel_counts = (
        executions_qs.values('channel')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    channel_stats = {item['channel'] or 'General': item['count'] for item in channel_counts}

    # Recent Workflows & Executions
    recent_workflows = workflows_qs.order_by('-updated_at')[:5]
    recent_executions = executions_qs.select_related('workflow', 'contact').order_by('-started_at')[:8]
    recent_failures = executions_qs.filter(status=WorkflowExecution.Status.FAILED).select_related('workflow').order_by('-started_at')[:5]
    most_used_workflows = workflows_qs.filter(execution_count__gt=0).order_by('-execution_count')[:4]

    # Quotas & Settings
    auto_settings = AutomationSettings.get_for_business(business)
    templates = WorkflowTemplates.get_all_templates()[:3]

    context = {
        'business': business,
        'total_workflows': total_workflows,
        'active_workflows': active_workflows,
        'paused_workflows': paused_workflows,
        'draft_workflows': draft_workflows,
        'total_executions': total_executions,
        'completed_executions': completed_executions,
        'failed_executions': failed_executions,
        'running_executions': running_executions,
        'waiting_executions': waiting_executions,
        'success_rate': success_rate,
        'executions_today': executions_today,
        'channel_stats': channel_stats,
        'recent_workflows': recent_workflows,
        'recent_executions': recent_executions,
        'recent_failures': recent_failures,
        'most_used_workflows': most_used_workflows,
        'auto_settings': auto_settings,
        'templates': templates,
        'is_admin': _is_admin(request.user, business),
    }
    return render(request, 'automation/dashboard.html', context)


# ── 2. Workflows Management ──────────────────────────────────────────────────────────

@login_required
@business_access_required
def workflow_list_view(request: HttpRequest) -> HttpResponse:
    """Lists all workflows for the tenant with search and status filters."""
    business = get_current_business(request)
    status_filter = request.GET.get('status', '').strip().upper()
    search_query = request.GET.get('q', '').strip()

    qs = Workflow.objects.filter(business=business, is_template=False)

    if status_filter and status_filter in Workflow.Status.values:
        qs = qs.filter(status=status_filter)

    if search_query:
        qs = qs.filter(Q(name__icontains=search_query) | Q(description__icontains=search_query))

    paginator = Paginator(qs.order_by('-updated_at'), 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'automation/workflow_list.html', {
        'page_obj': page_obj,
        'status_filter': status_filter,
        'search_query': search_query,
        'total_count': qs.count(),
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def workflow_create_view(request: HttpRequest) -> HttpResponse:
    """Creates a new workflow for the business with an initial starter trigger."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_workflows')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip() or 'Untitled Automation'
        description = request.POST.get('description', '').strip()
        trigger_type = request.POST.get('trigger_type', Workflow.TriggerType.NEW_MESSAGE)

        initial_definition = {
            "nodes": [
                {
                    "id": "trigger_1",
                    "type": trigger_type,
                    "name": "New Inbound Message",
                    "position": {"x": 100, "y": 200},
                    "config": {"channels": ["WHATSAPP", "FACEBOOK", "INSTAGRAM"]},
                }
            ],
            "connections": [],
            "viewport": {"x": 0, "y": 0, "zoom": 1.0},
        }

        workflow = Workflow.objects.create(
            business=business,
            name=name,
            description=description,
            trigger_type=trigger_type,
            workflow_definition=initial_definition,
            created_by=request.user,
            updated_by=request.user,
            status=Workflow.Status.DRAFT,
        )
        workflow.sync_nodes_and_connections_from_definition()
        messages.success(request, f"Workflow '{workflow.name}' created.")
        return redirect('automation_workflow_builder', workflow_id=workflow.id)

    return redirect('automation_workflows')


@login_required
@business_access_required
@require_POST
def workflow_duplicate_view(request: HttpRequest, workflow_id: int) -> HttpResponse:
    """Clones a workflow including its graph definition and saves it in DRAFT state."""
    business = get_current_business(request)
    original = get_object_or_404(Workflow, pk=workflow_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_workflows')

    clone = Workflow.objects.create(
        business=business,
        name=f"{original.name} (Copy)",
        description=original.description,
        trigger_type=original.trigger_type,
        workflow_definition=original.workflow_definition,
        created_by=request.user,
        updated_by=request.user,
        status=Workflow.Status.DRAFT,
    )
    clone.sync_nodes_and_connections_from_definition()
    messages.success(request, f"Workflow duplicated as '{clone.name}'.")
    return redirect('automation_workflow_builder', workflow_id=clone.id)


@login_required
@business_access_required
@require_POST
def workflow_delete_view(request: HttpRequest, workflow_id: int) -> HttpResponse:
    """Deletes a workflow and all associated node definitions."""
    business = get_current_business(request)
    workflow = get_object_or_404(Workflow, pk=workflow_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_workflows')

    workflow_name = workflow.name
    workflow.delete()
    messages.success(request, f"Workflow '{workflow_name}' was deleted.")
    return redirect('automation_workflows')


@login_required
@business_access_required
@require_POST
def workflow_toggle_status_view(request: HttpRequest, workflow_id: int) -> HttpResponse:
    """Toggles workflow between ACTIVE and PAUSED status with validation checks."""
    business = get_current_business(request)
    workflow = get_object_or_404(Workflow, pk=workflow_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_workflows')

    if workflow.status == Workflow.Status.ACTIVE:
        workflow.pause()
        messages.info(request, f"Workflow '{workflow.name}' is now paused.")
    else:
        # Validate before activation
        val = WorkflowValidator.validate(workflow.workflow_definition, business=business)
        if not val.is_valid:
            messages.error(request, f"Cannot activate workflow: {val.errors[0]}")
            return redirect('automation_workflow_builder', workflow_id=workflow.id)

        # Check tenant active workflows quota
        auto_settings = AutomationSettings.get_for_business(business)
        active_count = Workflow.objects.filter(business=business, status=Workflow.Status.ACTIVE).count()
        if active_count >= auto_settings.max_active_workflows:
            messages.error(request, f"Subscription limit reached: Maximum {auto_settings.max_active_workflows} active workflows allowed.")
            return redirect('automation_workflows')

        workflow.activate()
        messages.success(request, f"Workflow '{workflow.name}' is now active!")

    return redirect('automation_workflows')


# ── 3. Visual Workflow Builder Canvas ────────────────────────────────────────────────

@login_required
@business_access_required
def workflow_builder_view(request: HttpRequest, workflow_id: int) -> HttpResponse:
    """
    Renders the modern visual drag-and-drop workflow canvas:
    Left Sidebar: Searchable Node Library categorized with theme colors.
    Center Canvas: Zoomable, pannable, interactive grid with SVG curved connections.
    Right Sidebar: Context-sensitive inspector panel for editing selected node configs.
    """
    business = get_current_business(request)
    workflow = get_object_or_404(Workflow, pk=workflow_id, business=business)

    # Active channel connections for dropdowns in node configs
    channel_conns = ChannelConnection.objects.filter(
        business=business, status=ChannelConnection.Status.CONNECTED
    )

    definition_json = json.dumps(workflow.workflow_definition or {
        "nodes": [],
        "connections": [],
        "viewport": {"x": 0, "y": 0, "zoom": 1.0}
    })

    return render(request, 'automation/workflow_builder.html', {
        'workflow': workflow,
        'definition_json': definition_json,
        'channel_conns': channel_conns,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
@require_POST
def workflow_save_definition_api(request: HttpRequest, workflow_id: int) -> JsonResponse:
    """
    AJAX endpoint for saving updated workflow canvas graph (nodes, connections, coordinates).
    Runs validation, syncs relational tables, and increments version.
    """
    business = get_current_business(request)
    workflow = get_object_or_404(Workflow, pk=workflow_id, business=business)

    if not _is_admin(request.user, business):
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)

    try:
        body = json.loads(request.body.decode('utf-8'))
    except Exception as exc:
        return JsonResponse({'success': False, 'error': f'Invalid JSON payload: {exc}'}, status=400)

    name = body.get('name', '').strip()
    if name:
        workflow.name = name

    definition = body.get('definition', {})
    val_result = WorkflowValidator.validate(definition, business=business)

    with transaction.atomic():
        workflow.workflow_definition = definition
        workflow.version += 1
        workflow.updated_by = request.user
        if val_result.trigger_type:
            workflow.trigger_type = val_result.trigger_type
        workflow.save()
        workflow.sync_nodes_and_connections_from_definition()

    return JsonResponse({
        'success': True,
        'version': workflow.version,
        'validation': val_result.to_dict(),
        'message': 'Workflow saved successfully.',
    })


@login_required
@business_access_required
@require_POST
def workflow_test_run_api(request: HttpRequest, workflow_id: int) -> JsonResponse:
    """
    Simulates execution of the workflow in a sandboxed test environment
    and returns step-by-step traces for visualization in the builder.
    """
    business = get_current_business(request)
    workflow = get_object_or_404(Workflow, pk=workflow_id, business=business)

    try:
        body = json.loads(request.body.decode('utf-8')) if request.body else {}
    except Exception:
        body = {}

    test_message = body.get('message', 'Hello, do you have pricing details?')
    test_channel = body.get('channel', 'WHATSAPP')

    # Execute simulation via backend execution engine
    from apps.automation.services.workflow_executor import WorkflowExecutionEngine
    execution, trace = WorkflowExecutionEngine.execute_simulation(
        workflow=workflow,
        business=business,
        sample_message=test_message,
        channel=test_channel,
    )

    return JsonResponse({
        'success': True,
        'execution_id': execution.id if execution else None,
        'status': execution.status if execution else 'COMPLETED',
        'trace': trace,
    })


# ── 4. Workflow Template Gallery ─────────────────────────────────────────────────────

@login_required
@business_access_required
def workflow_templates_view(request: HttpRequest) -> HttpResponse:
    """Lists pre-built workflow templates across categories."""
    business = get_current_business(request)
    templates = WorkflowTemplates.get_all_templates()

    return render(request, 'automation/workflow_templates.html', {
        'templates': templates,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
@require_POST
def workflow_instantiate_template_view(request: HttpRequest, template_id: str) -> HttpResponse:
    """Instantiates a curated template as a new workflow for the current business."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_templates')

    all_tpls = {t['template_id']: t for t in WorkflowTemplates.get_all_templates()}
    tpl = all_tpls.get(template_id)

    if not tpl:
        messages.error(request, "Template not found.")
        return redirect('automation_templates')

    workflow = Workflow.objects.create(
        business=business,
        name=tpl['name'],
        description=tpl['description'],
        trigger_type=tpl['trigger_type'],
        workflow_definition=tpl['definition'],
        template_category=tpl.get('category', ''),
        created_by=request.user,
        updated_by=request.user,
        status=Workflow.Status.DRAFT,
    )
    workflow.sync_nodes_and_connections_from_definition()
    messages.success(request, f"Template '{tpl['name']}' instantiated! You can now customize and activate it.")
    return redirect('automation_workflow_builder', workflow_id=workflow.id)


# ── 5. Execution Telemetry & Detail ──────────────────────────────────────────────────

@login_required
@business_access_required
def workflow_executions_view(request: HttpRequest) -> HttpResponse:
    """Execution history logs with channel, workflow, and status filters."""
    business = get_current_business(request)
    status_filter = request.GET.get('status', '').strip().upper()
    workflow_id = request.GET.get('workflow_id', '').strip()

    qs = WorkflowExecution.objects.filter(business=business).select_related('workflow', 'contact')

    if status_filter and status_filter in WorkflowExecution.Status.values:
        qs = qs.filter(status=status_filter)

    if workflow_id and workflow_id.isdigit():
        qs = qs.filter(workflow_id=int(workflow_id))

    paginator = Paginator(qs.order_by('-started_at'), 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    workflows_list = Workflow.objects.filter(business=business).only('id', 'name')

    return render(request, 'automation/execution_history.html', {
        'page_obj': page_obj,
        'status_filter': status_filter,
        'selected_workflow_id': workflow_id,
        'workflows_list': workflows_list,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def workflow_execution_detail_view(request: HttpRequest, execution_id: int) -> HttpResponse:
    """Detailed timeline view for an individual workflow execution."""
    business = get_current_business(request)
    execution = get_object_or_404(
        WorkflowExecution.objects.select_related('workflow', 'conversation', 'contact'),
        pk=execution_id,
        business=business,
    )

    steps = execution.steps.all().order_by('id')

    return render(request, 'automation/execution_detail.html', {
        'execution': execution,
        'steps': steps,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
@require_POST
def workflow_execution_retry_view(request: HttpRequest, execution_id: int) -> HttpResponse:
    """Retries a failed workflow execution."""
    business = get_current_business(request)
    execution = get_object_or_404(WorkflowExecution, pk=execution_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('automation_executions')

    if execution.status != WorkflowExecution.Status.FAILED:
        messages.warning(request, "Only failed executions can be retried.")
        return redirect('automation_execution_detail', execution_id=execution.id)

    from apps.automation.services.workflow_executor import WorkflowExecutionEngine
    retry_ok = WorkflowExecutionEngine.retry_execution(execution)

    if retry_ok:
        messages.success(request, f"Execution #{execution.id} restarted successfully.")
    else:
        messages.error(request, f"Could not retry execution #{execution.id}.")

    return redirect('automation_execution_detail', execution_id=execution.id)


# ── 6. Business Automation Settings ──────────────────────────────────────────────────

@login_required
@business_access_required
def automation_settings_view(request: HttpRequest) -> HttpResponse:
    """Configures tenant-specific automation quotas, execution timeouts, and feature toggles."""
    business = get_current_business(request)
    auto_settings = AutomationSettings.get_for_business(business)

    if request.method == 'POST':
        if not _is_admin(request.user, business):
            messages.error(request, "Permission denied.")
            return redirect('automation_settings')

        auto_settings.automation_enabled = 'automation_enabled' in request.POST
        try:
            auto_settings.default_execution_timeout = int(request.POST.get('default_execution_timeout', 30))
        except ValueError:
            auto_settings.default_execution_timeout = 30

        auto_settings.save()
        messages.success(request, "Automation settings saved.")
        return redirect('automation_settings')

    # Calculate actual usage metrics
    active_count = Workflow.objects.filter(business=business, status=Workflow.Status.ACTIVE).count()
    first_of_month = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_executions = WorkflowExecution.objects.filter(business=business, started_at__gte=first_of_month).count()

    return render(request, 'automation/automation_settings.html', {
        'auto_settings': auto_settings,
        'active_workflows_count': active_count,
        'monthly_executions_count': month_executions,
        'is_admin': _is_admin(request.user, business),
    })
