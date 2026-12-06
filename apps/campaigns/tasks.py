"""Celery background tasks for campaign scheduling, queue dispatching, status sync, and durable recovery."""
from __future__ import annotations

import logging
from celery import shared_task
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(name='apps.campaigns.tasks.execute_scheduled_campaign')
def execute_scheduled_campaign(campaign_id: int, business_id: int | None = None) -> dict:
    """Dispatches messages for a scheduled or active campaign."""
    from apps.businesses.models import Business
    from apps.businesses.schema_manager import tenant_schema_context
    from apps.campaigns.services.sending_service import CampaignSendingService

    biz = Business.objects.filter(pk=business_id).first() if business_id else None
    logger.info("Executing campaign task for #%d", campaign_id)
    with tenant_schema_context(biz):
        result = CampaignSendingService.execute_campaign(campaign_id, expected_business_id=business_id)
    return result


@shared_task(name='apps.campaigns.tasks.check_scheduled_campaigns')
def check_scheduled_campaigns() -> dict:
    """
    Periodic Celery Beat task that identifies campaigns due for dispatch (including
    resuming SENDING campaigns with eligible PENDING/retryable recipients) and triggers execution.
    Uses PostgreSQL skip_locked to prevent duplicate triggers across overlapping beat workers.
    """
    from django.db.models import Q
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.campaigns.models import Campaign, CampaignRecipient

    now = timezone.now()
    triggered = 0

    for _biz in iter_provisioned_businesses():
        due_pairs: list[tuple[int, int]] = []
        with transaction.atomic():
            due_qs = (
                Campaign.objects.select_for_update(skip_locked=True)
                .filter(
                    Q(status=Campaign.Status.SCHEDULED, scheduled_at__lte=now)
                    | Q(status=Campaign.Status.SENDING)
                )
                .values_list('id', 'business_id')[:50]
            )
            for cid, bid in due_qs:
                has_due_pending = CampaignRecipient.objects.filter(
                    campaign_id=cid,
                    status=CampaignRecipient.Status.PENDING,
                ).filter(
                    Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
                ).exists()
                camp_status = Campaign.objects.filter(pk=cid).values_list('status', flat=True).first()
                if camp_status == Campaign.Status.SCHEDULED or has_due_pending:
                    due_pairs.append((cid, bid))

        for cid, bid in due_pairs:
            try:
                execute_scheduled_campaign.delay(cid, bid)
                triggered += 1
            except Exception as exc:
                logger.error("Failed triggering due campaign #%d: %s", cid, exc)

    logger.info("check_scheduled_campaigns: triggered %d campaigns", triggered)
    return {'due_campaigns_triggered': triggered}


@shared_task(name='apps.campaigns.tasks.sync_campaign_delivery_statuses')
def sync_campaign_delivery_statuses() -> dict:
    """
    Periodic fallback task that synchronizes message delivery, read, and failed
    events from Unified Inbox Message records to CampaignRecipient via the state machine.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.campaigns.models import CampaignEvent, CampaignRecipient
    from apps.campaigns.services.state_machine import (
        CampaignRecipientStateMachine,
        InvalidRecipientTransitionError,
    )
    from apps.unified_inbox.models import Message

    updated_count = 0
    for _biz in iter_provisioned_businesses():
        pending_sync = CampaignRecipient.objects.filter(
            status__in=[CampaignRecipient.Status.SENT, CampaignRecipient.Status.DELIVERED],
            message__isnull=False,
        ).select_related('message')[:200]

        for r in pending_sync:
            msg = r.message
            if not msg:
                continue

            try:
                if msg.delivery_status == Message.DeliveryStatus.READ and r.status != CampaignRecipient.Status.READ:
                    CampaignRecipientStateMachine.transition(
                        r.id,
                        CampaignRecipient.Status.READ,
                        business=r.business,
                        event_type=CampaignEvent.EventType.READ,
                        event_details={'source': 'periodic_sync', 'message_id': msg.id},
                        event_timestamp=msg.read_at or timezone.now(),
                        allow_same_noop=True,
                    )
                    updated_count += 1
                elif msg.delivery_status == Message.DeliveryStatus.DELIVERED and r.status == CampaignRecipient.Status.SENT:
                    CampaignRecipientStateMachine.transition(
                        r.id,
                        CampaignRecipient.Status.DELIVERED,
                        business=r.business,
                        event_type=CampaignEvent.EventType.DELIVERED,
                        event_details={'source': 'periodic_sync', 'message_id': msg.id},
                        event_timestamp=msg.delivered_at or timezone.now(),
                        allow_same_noop=True,
                    )
                    updated_count += 1
                elif msg.delivery_status == Message.DeliveryStatus.FAILED and r.status == CampaignRecipient.Status.SENT:
                    CampaignRecipientStateMachine.transition(
                        r.id,
                        CampaignRecipient.Status.FAILED,
                        business=r.business,
                        event_type=CampaignEvent.EventType.FAILED,
                        event_details={'source': 'periodic_sync', 'message_id': msg.id},
                        event_timestamp=msg.failed_at or timezone.now(),
                        update_fields_extra={
                            'dispatch_outcome': CampaignRecipient.DispatchOutcome.REJECTED,
                            'error_code': msg.error_code or '',
                            'error_message': (msg.error_message or '')[:500],
                        },
                        allow_same_noop=True,
                    )
                    updated_count += 1
            except InvalidRecipientTransitionError:
                continue

    return {'synced_recipients': updated_count}


@shared_task(name='apps.campaigns.tasks.recover_stalled_campaigns_task')
def recover_stalled_campaigns_task() -> dict:
    """
    Periodic recovery task that recovers expired PROCESSING leases (excluding
    UNKNOWN ambiguous timeouts), completes stalled campaigns, and reconciles counters.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses
    from apps.campaigns.services.reconciliation_service import CampaignReconciliationService

    totals = {'campaigns_checked': 0, 'total_discrepancies': 0, 'repairs_applied': 0}
    for _biz in iter_provisioned_businesses():
        report = CampaignReconciliationService.reconcile_business(dry_run=False)
        totals['campaigns_checked'] += report.get('campaigns_checked', 0)
        totals['total_discrepancies'] += report.get('total_discrepancies', 0)
        totals['repairs_applied'] += report.get('repairs_applied', 0)

    logger.info(
        "recover_stalled_campaigns_task: checked=%d discrepancies=%d repaired=%d",
        totals['campaigns_checked'],
        totals['total_discrepancies'],
        totals['repairs_applied'],
    )
    return totals


@shared_task(name='apps.campaigns.tasks.dispatch_campaign_automation_event')
def dispatch_campaign_automation_event(business_id: int, event_type: str, context_data: dict | None = None) -> dict:
    """Fires matching active automation workflows when campaign events occur."""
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
            elif event_type.lower() in wf_trigger.lower():
                match = True

            if match:
                try:
                    engine = WorkflowExecutionEngine(workflow=wf)
                    engine.execute(trigger_payload=context_data or {})
                    matched += 1
                except Exception as exc:
                    logger.warning("Error triggering workflow #%d for campaign event %s: %s", wf.id, event_type, exc)

    return {'event_type': event_type, 'workflows_triggered': matched}
