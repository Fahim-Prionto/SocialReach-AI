"""Celery background tasks for the SocialReach AI CRM module."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(name='apps.crm.tasks.send_followup_reminders')
def send_followup_reminders() -> dict:
    """
    Periodic task to check due/upcoming follow-ups and send in-app notifications
    to assigned employees. Prevents duplicate reminders via `reminder_sent`.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.crm.models import FollowUp
    from apps.notifications.models import Notification

    today = max(timezone.localdate(), date.today())
    notified_count = 0

    for _biz in iter_provisioned_businesses():
        followups = FollowUp.objects.filter(
            status=FollowUp.Status.PENDING,
            reminder_sent=False,
            scheduled_date__lte=today,
            assigned_to__isnull=False,
        ).select_related('business', 'assigned_to', 'customer', 'lead')

        for fu in followups:
            try:
                if not getattr(fu.assigned_to, 'is_active', True):
                    continue
                target_name = fu.lead.name if fu.lead else (fu.customer.name if fu.customer else 'Customer')
                title = f"Follow-up Due: {fu.title}"
                msg = f"You have a scheduled follow-up with {target_name} ({fu.get_followup_type_display()}) due on {fu.scheduled_date}."

                Notification.objects.create(
                    business=fu.business,
                    recipient=fu.assigned_to,
                    title=title,
                    message=msg,
                    notification_type=Notification.Type.WARNING if fu.priority == 'HIGH' else Notification.Type.INFO,
                    target_url=f"/business/crm/followups/{fu.id}/",
                )
                fu.reminder_sent = True
                fu.save(update_fields=['reminder_sent'])
                notified_count += 1
            except Exception as exc:
                logger.error("Failed sending reminder for followup %s: %s", getattr(fu, 'id', None), exc)

    logger.info("send_followup_reminders: sent %d notifications", notified_count)
    return {'reminders_sent': notified_count}


@shared_task(name='apps.crm.tasks.generate_monthly_targets_report')
def generate_monthly_targets_report(business_id: int | None = None) -> dict:
    """
    Computes achievements for active monthly/quarterly/yearly sales targets,
    updates SalesTarget.achieved_amount from confirmed sales, and dispatches
    in-app summary notifications to employees.
    """
    import calendar
    from decimal import Decimal
    from django.db.models import Sum
    from apps.businesses.models import Business
    from apps.businesses.schema_manager import tenant_schema_context
    from apps.crm.models import SalesTarget, Sale
    from apps.notifications.models import Notification

    today = timezone.localdate()
    biz_qs = Business.objects.filter(schema_provisioned=True).exclude(schema_name__isnull=True).exclude(schema_name='')
    if business_id:
        biz_qs = biz_qs.filter(pk=business_id)

    updated_count = 0
    notifications_sent = 0

    for biz in list(biz_qs):
        with tenant_schema_context(biz):
            qs = SalesTarget.objects.filter(business=biz).select_related('business', 'employee')
            for target in qs:
                try:
                    start_date = target.start_date
                    end_date = target.end_date

                    if not start_date or not end_date:
                        year = target.year or today.year
                        if target.period == SalesTarget.Period.MONTHLY:
                            month = target.month or today.month
                            _, last_day = calendar.monthrange(year, month)
                            start_date = date(year, month, 1)
                            end_date = date(year, month, last_day)
                        elif target.period == SalesTarget.Period.QUARTERLY:
                            q = target.quarter or ((today.month - 1) // 3 + 1)
                            start_month = (q - 1) * 3 + 1
                            end_month = start_month + 2
                            _, last_day = calendar.monthrange(year, end_month)
                            start_date = date(year, start_month, 1)
                            end_date = date(year, end_month, last_day)
                        else:  # YEARLY
                            start_date = date(year, 1, 1)
                            end_date = date(year, 12, 31)

                    sales_qs = Sale.objects.filter(
                        business=target.business,
                        salesperson=target.employee,
                        status__in=[Sale.Status.COMPLETED, Sale.Status.PROCESSING],
                        sale_date__gte=start_date,
                        sale_date__lte=end_date,
                    )
                    total_achieved = sales_qs.aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')
                    target.achieved_amount = total_achieved
                    target.save(update_fields=['achieved_amount', 'updated_at'])
                    updated_count += 1

                    if target.employee and getattr(target.employee, 'is_active', True):
                        pct = target.achievement_percentage
                        period_label = target.get_period_display()
                        title = f"Sales Target Update: {period_label} {target.year}"
                        msg = f"Your sales target achievement is {pct}% (${total_achieved} of ${target.target_amount})."
                        Notification.objects.create(
                            business=target.business,
                            recipient=target.employee,
                            title=title,
                            message=msg,
                            notification_type=Notification.Type.SUCCESS if pct >= 100 else Notification.Type.INFO,
                            target_url="/business/crm/targets/",
                        )
                        notifications_sent += 1
                except Exception as exc:
                    logger.error("Error processing sales target %s: %s", getattr(target, 'id', None), exc)

    logger.info(
        "generate_monthly_targets_report: updated %d targets, sent %d notifications",
        updated_count, notifications_sent
    )
    return {'targets_updated': updated_count, 'notifications_sent': notifications_sent}


@shared_task(name='apps.crm.tasks.mark_missed_followups')
def mark_missed_followups() -> dict:
    """
    Marks past PENDING follow-ups as MISSED if scheduled_date was before today.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.crm.models import FollowUp

    yesterday = timezone.localdate() - timedelta(days=1)
    updated = 0
    for _biz in iter_provisioned_businesses():
        updated += FollowUp.objects.filter(
            status=FollowUp.Status.PENDING,
            scheduled_date__lte=yesterday,
        ).update(status=FollowUp.Status.MISSED)

    logger.info("mark_missed_followups: marked %d followups as MISSED", updated)
    return {'missed_followups_marked': updated}


@shared_task(name='apps.crm.tasks.mark_overdue_invoices')
def mark_overdue_invoices() -> dict:
    """
    Marks unpaid/partially paid invoices past their due date as OVERDUE.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.crm.models import Invoice

    today = max(timezone.localdate(), date.today())
    updated = 0
    for _biz in iter_provisioned_businesses():
        updated += Invoice.objects.filter(
            status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID],
            due_date__lt=today,
        ).update(status=Invoice.Status.OVERDUE)

    logger.info("mark_overdue_invoices: marked %d invoices as OVERDUE", updated)
    return {'overdue_invoices_marked': updated}


@shared_task(name='apps.crm.tasks.dispatch_crm_automation_event')
def dispatch_crm_automation_event(business_id: int, event_type: str, context_data: dict | None = None) -> dict:
    """
    Asynchronously fires matching active automation workflows when CRM events occur.
    Guards against recursive loops with max execution checks.
    """
    from apps.automation.models import Workflow
    from apps.automation.services.workflow_executor import WorkflowExecutionEngine
    from apps.businesses.models import Business
    from apps.businesses.schema_manager import tenant_schema_context

    try:
        business = Business.objects.get(id=business_id)
    except Business.DoesNotExist:
        return {'status': 'business_not_found'}

    matched = 0
    with tenant_schema_context(business):
        active_workflows = Workflow.objects.filter(
            business=business,
            status=Workflow.Status.ACTIVE,
            is_template=False,
        )

        for wf in active_workflows:
            match = False
            wf_trigger = (wf.trigger_type or '').strip()
            if wf_trigger == event_type or wf_trigger.lower() == f"trigger.{event_type.lower()}":
                match = True
            elif event_type == 'LEAD_CREATED' and wf_trigger == Workflow.TriggerType.LEAD_CREATED:
                match = True
            elif event_type in ('CUSTOMER_CREATED', 'CONTACT_CREATED') and wf_trigger == Workflow.TriggerType.CONTACT_CREATED:
                match = True
            elif event_type == 'LEAD_STAGE_CHANGED' and wf_trigger in (Workflow.TriggerType.STATUS_CHANGED, 'trigger.lead_stage_changed'):
                match = True
            elif event_type.lower() in wf_trigger.lower():
                match = True

            if match:
                try:
                    engine = WorkflowExecutionEngine(workflow=wf)
                    engine.execute(trigger_payload=context_data or {})
                    matched += 1
                except Exception as exc:
                    logger.warning("Error triggering workflow %d for CRM event %s: %s", wf.id, event_type, exc)

    return {'event_type': event_type, 'workflows_triggered': matched}
