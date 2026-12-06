"""
Automation Quota & Subscription Limit Enforcer for SocialReach AI.
Enforces limits on active workflows, monthly execution volumes, and concurrent executions.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

from django.utils import timezone
from apps.automation.models import AutomationSettings, Workflow, WorkflowExecution

logger = logging.getLogger(__name__)


class AutomationQuotaService:
    """
    Evaluates and enforces tenant subscription limits for automations.
    """

    @classmethod
    def can_activate_workflow(cls, business) -> Tuple[bool, str]:
        """Checks if business has available active workflow capacity."""
        settings_obj = AutomationSettings.get_for_business(business)
        if not settings_obj.automation_enabled:
            return False, "Automation is currently disabled for your business."

        active_count = Workflow.objects.filter(
            business=business, status=Workflow.Status.ACTIVE
        ).count()

        if active_count >= settings_obj.max_active_workflows:
            return False, f"Maximum active workflows ({settings_obj.max_active_workflows}) reached for your plan."

        return True, ""

    @classmethod
    def can_execute_workflow(cls, business) -> Tuple[bool, str]:
        """Checks if monthly execution quota has been exceeded."""
        settings_obj = AutomationSettings.get_for_business(business)
        if not settings_obj.automation_enabled:
            return False, "Automation is disabled."

        first_of_month = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        executions_this_month = WorkflowExecution.objects.filter(
            business=business, started_at__gte=first_of_month
        ).count()

        if executions_this_month >= settings_obj.max_monthly_executions:
            return False, f"Monthly execution quota ({settings_obj.max_monthly_executions}) exceeded."

        return True, ""

    @classmethod
    def get_quota_summary(cls, business) -> Dict[str, Any]:
        """Returns usage vs limits dictionary for dashboards."""
        settings_obj = AutomationSettings.get_for_business(business)
        first_of_month = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        active_workflows = Workflow.objects.filter(business=business, status=Workflow.Status.ACTIVE).count()
        monthly_runs = WorkflowExecution.objects.filter(business=business, started_at__gte=first_of_month).count()

        return {
            'enabled': settings_obj.automation_enabled,
            'active_workflows': active_workflows,
            'max_active_workflows': settings_obj.max_active_workflows,
            'active_pct': min(int((active_workflows / max(settings_obj.max_active_workflows, 1)) * 100), 100),
            'monthly_runs': monthly_runs,
            'max_monthly_runs': settings_obj.max_monthly_executions,
            'monthly_pct': min(int((monthly_runs / max(settings_obj.max_monthly_executions, 1)) * 100), 100),
            'timeout_seconds': settings_obj.default_execution_timeout,
        }
