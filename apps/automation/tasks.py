"""
Celery Background Tasks for SocialReach AI Workflow Builder.
Production-hardened with:
- Atomic select_for_update schedule locking (prevents double-processing after Celery restart)
- Stall recovery periodic task
- Execution log pruning for GDPR / retention compliance
- Worker-restart resilience via PostgreSQL-backed schedule recovery
"""
from __future__ import annotations

import logging
import socket
from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.automation.models import Workflow, WorkflowExecution, WorkflowSchedule, WorkflowTriggerEvent
from apps.automation.services.workflow_executor import WorkflowExecutionEngine
from apps.unified_inbox.models import Conversation

logger = logging.getLogger(__name__)

WORKER_ID = socket.gethostname()


@shared_task(bind=True, max_retries=2, default_retry_delay=10)
def process_workflow_trigger_task(
    self,
    workflow_id: int,
    conversation_id: int | None = None,
    contact_id: int | None = None,
    message_id: int | None = None,
    channel: str = "WHATSAPP",
    idempotency_key: str | None = None,
) -> bool:
    """
    Asynchronously executes a workflow triggered by an inbound channel or CRM event.
    """
    try:
        workflow = Workflow.objects.select_related('business').get(pk=workflow_id)
        if workflow.status != Workflow.Status.ACTIVE:
            logger.info("Workflow #%d is not ACTIVE; skipping task execution.", workflow_id)
            return False

        conversation = Conversation.objects.filter(pk=conversation_id).first() if conversation_id else None
        from apps.contacts.models import Contact
        contact = Contact.objects.filter(pk=contact_id).first() if contact_id else None
        from apps.unified_inbox.models import Message
        message = Message.objects.filter(pk=message_id).first() if message_id else None

        WorkflowExecutionEngine.execute_workflow(
            workflow=workflow,
            conversation=conversation,
            contact=contact,
            message=message,
            channel=channel,
            idempotency_key=idempotency_key,
        )
        return True

    except Exception as exc:
        logger.exception("Failed executing workflow #%d in task: %s", workflow_id, exc)
        return False


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def resume_workflow_schedule_task(self, schedule_id: int) -> bool:
    """
    Resumes a paused/delayed workflow execution when its delay timer elapses.

    Uses PostgreSQL select_for_update to prevent double-processing when:
    - Celery restarts and re-queues the same task
    - Two workers race to process the same schedule
    """
    try:
        with transaction.atomic():
            # Atomic lock on the schedule row only (of=('self',)) to prevent locking joined tables
            try:
                schedule = (
                    WorkflowSchedule.objects
                    .select_for_update(of=('self',))
                    .select_related('workflow', 'execution', 'business')
                    .get(pk=schedule_id)
                )
            except WorkflowSchedule.DoesNotExist:
                logger.error("WorkflowSchedule #%d not found.", schedule_id)
                return False

            if schedule.status != WorkflowSchedule.Status.PENDING:
                logger.info("Schedule #%d is not PENDING (%s); skipping.", schedule_id, schedule.status)
                return False

            execution = schedule.execution
            if not execution or execution.status != WorkflowExecution.Status.WAITING:
                logger.info("Execution for schedule #%d is not WAITING; cancelling schedule.", schedule_id)
                schedule.status = WorkflowSchedule.Status.CANCELLED
                schedule.save(update_fields=['status'])
                return False

            # Verify Human Control Lock: re-check even if it was clear when scheduled
            conv = execution.conversation
            if conv:
                from apps.ai_assistant.models import AIConversationState
                state = AIConversationState.objects.filter(conversation=conv).first()
                if state and state.mode == AIConversationState.ControlMode.HUMAN_ACTIVE:
                    logger.info(
                        "Cancelling delayed schedule #%d: conversation #%d is now in HUMAN_ACTIVE state.",
                        schedule_id, conv.pk,
                    )
                    schedule.status = WorkflowSchedule.Status.CANCELLED
                    schedule.save(update_fields=['status'])
                    execution.status = WorkflowExecution.Status.CANCELLED
                    execution.error_summary = "Cancelled: human agent took control of the conversation during delay."
                    execution.completed_at = timezone.now()
                    execution.save(update_fields=['status', 'error_summary', 'completed_at'])
                    return True

                # Check workflow still ACTIVE (may have been paused/archived during delay)
                schedule.workflow.refresh_from_db(fields=['status'])
                if schedule.workflow.status != Workflow.Status.ACTIVE:
                    logger.info(
                        "Cancelling schedule #%d: workflow #%d is no longer ACTIVE.",
                        schedule_id, schedule.workflow.pk,
                    )
                    schedule.status = WorkflowSchedule.Status.CANCELLED
                    schedule.save(update_fields=['status'])
                    execution.status = WorkflowExecution.Status.CANCELLED
                    execution.error_summary = "Cancelled: workflow was deactivated during the delay period."
                    execution.completed_at = timezone.now()
                    execution.save(update_fields=['status', 'error_summary', 'completed_at'])
                    return True

            # Claim the schedule atomically
            schedule.status = WorkflowSchedule.Status.PROCESSED
            schedule.locked_at = timezone.now()
            schedule.locked_by = WORKER_ID
            schedule.save(update_fields=['status', 'locked_at', 'locked_by'])

        # Resume execution OUTSIDE the transaction to avoid holding lock during long operations
        WorkflowExecutionEngine.execute_workflow(
            workflow=schedule.workflow,
            conversation=execution.conversation,
            contact=execution.contact,
            channel=execution.channel,
            resume_from_node_id=schedule.resume_node_id,
            existing_execution=execution,
        )
        return True

    except WorkflowSchedule.DoesNotExist:
        logger.error("WorkflowSchedule #%d not found.", schedule_id)
        return False
    except Exception as exc:
        logger.exception("Failed resuming workflow schedule #%d: %s", schedule_id, exc)
        # Increment retry counter and re-raise for Celery retry
        try:
            WorkflowSchedule.objects.filter(pk=schedule_id).update(
                retry_count=models.F('retry_count') + 1,
                last_error=str(exc)[:500],
            )
        except Exception:
            pass
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            WorkflowSchedule.objects.filter(pk=schedule_id).update(
                status=WorkflowSchedule.Status.CANCELLED,
                last_error=f"Max retries exceeded: {str(exc)[:400]}",
            )
            return False


@shared_task
def recover_stalled_executions_task() -> int:
    """
    Periodic Celery beat task.
    Marks RUNNING executions that have not progressed as FAILED (crashed workers).
    Should run every 5 minutes via Celery beat.
    """
    from apps.businesses.schema_manager import iter_provisioned_businesses

    timeout = 300
    total = 0
    for _biz in iter_provisioned_businesses():
        total += WorkflowExecutionEngine.recover_stalled_executions(timeout_seconds=timeout)
    logger.info("recover_stalled_executions_task: recovered %d stalled executions.", total)
    return total


@shared_task
def recover_orphaned_schedules_task() -> int:
    """
    Periodic Celery beat task.
    Re-queues PENDING WorkflowSchedules whose scheduled_for time has passed
    but were never picked up (e.g. Celery was completely offline during their eta).
    Should run every 2 minutes via Celery beat.
    """
    from apps.automation.tasks import resume_workflow_schedule_task as resume_task
    from apps.businesses.schema_manager import iter_provisioned_businesses

    now = timezone.now()
    re_queued = 0
    for _biz in iter_provisioned_businesses():
        orphaned = WorkflowSchedule.objects.filter(
            status=WorkflowSchedule.Status.PENDING,
            scheduled_for__lte=now,
            locked_at__isnull=True,
            retry_count__lt=3,
        ).select_related('execution')[:50]

        for schedule in orphaned:
            execution = schedule.execution
            if execution and execution.status == WorkflowExecution.Status.WAITING:
                try:
                    resume_task.apply_async(args=[schedule.pk])
                    re_queued += 1
                    logger.info("Re-queued orphaned schedule #%d.", schedule.pk)
                except Exception as exc:
                    logger.error("Could not re-queue orphaned schedule #%d: %s", schedule.pk, exc)

    return re_queued


@shared_task
def prune_execution_logs_task() -> int:
    """
    Periodic Celery beat task.
    Deletes WorkflowExecution and WorkflowExecutionStep records older than
    the per-business log_retention_days setting.
    Recommended: run once per day via Celery beat.
    """
    from apps.automation.models import AutomationSettings, WorkflowExecution
    from apps.businesses.schema_manager import iter_provisioned_businesses

    total_deleted = 0

    for _biz in iter_provisioned_businesses():
        for settings_obj in AutomationSettings.objects.select_related('business').all():
            retention_days = settings_obj.log_retention_days or 30
            cutoff = timezone.now() - timezone.timedelta(days=retention_days)
            deleted_count, _ = WorkflowExecution.objects.filter(
                business=settings_obj.business,
                status__in=[
                    WorkflowExecution.Status.COMPLETED,
                    WorkflowExecution.Status.CANCELLED,
                    WorkflowExecution.Status.FAILED,
                ],
                completed_at__lt=cutoff,
            ).delete()
            if deleted_count:
                logger.info(
                    "Pruned %d execution logs for business #%s (retention: %d days).",
                    deleted_count, settings_obj.business_id, retention_days,
                )
            total_deleted += deleted_count

    return total_deleted


# Import models at bottom to avoid circular import
from django.db import models  # noqa: E402
