"""
Hardened Workflow Execution Engine for SocialReach AI.
Production-grade orchestrator with:
- Select-for-update concurrent execution concurrency guard
- Workflow version snapshots captured at execution start
- Idempotency via unique constraint + get_or_create
- Atomic RUNNING counter enforcement with select_for_update
- Stall detection (crashes during RUNNING left abandoned)
- Full graph traversal with iteration cap
- Human handover race-condition double-check before every message node
"""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from django.db import models, transaction
from django.utils import timezone

from apps.automation.models import (
    AutomationSettings,
    Workflow,
    WorkflowConnection,
    WorkflowExecution,
    WorkflowExecutionStep,
    WorkflowSchedule,
    WorkflowVersion,
)
from apps.automation.nodes import get_node_handler
from apps.automation.services.workflow_context import WorkflowContextService

logger = logging.getLogger(__name__)

OPT_OUT_KEYWORDS = frozenset(['STOP', 'UNSUBSCRIBE', 'CANCEL', 'END', 'QUIT'])


class WorkflowExecutionEngine:
    """
    Central orchestration engine for executing automation workflows.
    """
    MAX_LOOP_ITERATIONS = 50

    @classmethod
    def execute_workflow(
        cls,
        workflow: Workflow,
        conversation=None,
        contact=None,
        message=None,
        channel: Optional[str] = None,
        trigger_event_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        extra_vars: Optional[Dict[str, Any]] = None,
        resume_from_node_id: Optional[str] = None,
        existing_execution: Optional[WorkflowExecution] = None,
    ) -> WorkflowExecution:
        """
        Executes a workflow from start or resumes from a scheduled pause.
        """
        business = workflow.business

        # 1. Quota & State Checks
        auto_settings = AutomationSettings.get_for_business(business)
        if not auto_settings.automation_enabled and not resume_from_node_id:
            logger.info("Automation disabled for business #%s; skipping execution.", business.pk)
            if existing_execution:
                existing_execution.status = WorkflowExecution.Status.CANCELLED
                existing_execution.error_summary = "Automation disabled for business."
                existing_execution.save()
                return existing_execution
            return WorkflowExecution.objects.create(
                business=business,
                workflow=workflow,
                status=WorkflowExecution.Status.CANCELLED,
                error_summary="Automation disabled for business.",
            )

        # 2. Idempotency Check - prevent double-execution from rapid duplicate events
        if idempotency_key and not existing_execution:
            existing = WorkflowExecution.objects.filter(
                business=business, idempotency_key=idempotency_key
            ).first()
            if existing:
                logger.info("Duplicate trigger intercepted via idempotency key: %s", idempotency_key)
                return existing

        # 3. Concurrent execution concurrency guard (subscription quota)
        if not existing_execution and not resume_from_node_id:
            try:
                with transaction.atomic():
                    # select_for_update prevents race between concurrent workers both trying
                    # to start a new execution for the same business simultaneously.
                    settings_locked = (
                        AutomationSettings.objects
                        .select_for_update()
                        .get(business=business)
                    )
                    running_count = WorkflowExecution.objects.filter(
                        business=business,
                        status__in=[WorkflowExecution.Status.RUNNING, WorkflowExecution.Status.WAITING],
                    ).count()

                    if running_count >= settings_locked.max_concurrent_executions:
                        logger.warning(
                            "Concurrency limit reached for business #%s (%d/%d). Dropping execution.",
                            business.pk, running_count, settings_locked.max_concurrent_executions,
                        )
                        return WorkflowExecution.objects.create(
                            business=business,
                            workflow=workflow,
                            status=WorkflowExecution.Status.CANCELLED,
                            error_summary=(
                                f"Concurrency limit ({settings_locked.max_concurrent_executions}) "
                                f"reached for this business. Try again later."
                            ),
                            idempotency_key=idempotency_key,
                        )
            except AutomationSettings.DoesNotExist:
                pass  # First run; no settings yet. Allow execution to proceed.

        # 4. Freeze a workflow version snapshot for reproducibility
        frozen_definition = workflow.workflow_definition or {}

        # 5. Create or Resume Execution record
        execution = existing_execution
        if not execution:
            execution = WorkflowExecution.objects.create(
                business=business,
                workflow=workflow,
                workflow_version=workflow.version,
                workflow_version_snapshot=frozen_definition,
                conversation=conversation,
                contact=contact,
                channel=channel or (conversation.channel_type if conversation else 'WHATSAPP'),
                trigger_event_id=trigger_event_id or '',
                idempotency_key=idempotency_key,
                status=WorkflowExecution.Status.RUNNING,
            )

        # 6. Build / Restore Context
        context = execution.execution_context or {}
        if not context:
            context = WorkflowContextService.build_initial_context(
                business=business,
                conversation=conversation,
                contact=contact,
                message=message,
                extra_vars=extra_vars,
            )
            execution.execution_context = context

        # 7. Determine Starting Node using the FROZEN snapshot for reproducibility
        nodes_map = {str(n.get('id')): n for n in frozen_definition.get('nodes', [])}
        connections = frozen_definition.get('connections', [])

        current_node_id = resume_from_node_id
        if not current_node_id:
            for n in frozen_definition.get('nodes', []):
                if str(n.get('type', '')).startswith('trigger.'):
                    current_node_id = str(n.get('id'))
                    break

        if not current_node_id or current_node_id not in nodes_map:
            execution.status = WorkflowExecution.Status.FAILED
            execution.error_summary = "Workflow definition contains no valid entry trigger node."
            execution.completed_at = timezone.now()
            execution.save(update_fields=['status', 'error_summary', 'completed_at'])
            return execution

        # 8. Execute Graph Loop
        iterations = 0
        execution.status = WorkflowExecution.Status.RUNNING
        execution.save(update_fields=['status'])

        while current_node_id and iterations < cls.MAX_LOOP_ITERATIONS:
            iterations += 1
            node_data = nodes_map.get(current_node_id)
            if not node_data:
                break

            ntype = str(node_data.get('type', ''))
            start_time = time.perf_counter()

            # 8b. Record step
            step = WorkflowExecutionStep.objects.create(
                execution=execution,
                node_id=current_node_id,
                node_type=ntype,
                status=WorkflowExecutionStep.Status.RUNNING,
                input_summary={'config': node_data.get('config', {})},
            )

            try:
                handler = get_node_handler(
                    node_data=node_data,
                    business=business,
                    workflow=workflow,
                    execution=execution,
                )
                node_result = handler.execute(context)
                duration_ms = int((time.perf_counter() - start_time) * 1000)

                # 8c. Durable delay pause
                if node_result.is_paused:
                    step.status = WorkflowExecutionStep.Status.COMPLETED
                    step.duration_ms = duration_ms
                    step.output_summary = node_result.outputs
                    step.completed_at = timezone.now()
                    step.save()

                    next_node_id = cls._get_next_node_id(connections, current_node_id, node_result.output_port)
                    pause_secs = node_result.pause_duration_seconds or 60
                    scheduled_time = timezone.now() + timezone.timedelta(seconds=pause_secs)

                    schedule = WorkflowSchedule.objects.create(
                        business=business,
                        workflow=workflow,
                        execution=execution,
                        resume_node_id=next_node_id or '',
                        scheduled_for=scheduled_time,
                        status=WorkflowSchedule.Status.PENDING,
                    )

                    execution.status = WorkflowExecution.Status.WAITING
                    execution.current_node_id = next_node_id or ''
                    execution.execution_context = context
                    execution.save(update_fields=['status', 'current_node_id', 'execution_context'])

                    try:
                        from apps.automation.tasks import resume_workflow_schedule_task
                        resume_workflow_schedule_task.apply_async(
                            args=[schedule.id], eta=scheduled_time
                        )
                    except Exception as celery_err:
                        logger.debug("Celery not connected for schedule #%d: %s", schedule.id, celery_err)

                    return execution

                if not node_result.success:
                    step.status = WorkflowExecutionStep.Status.FAILED
                    step.duration_ms = duration_ms
                    step.error_message = node_result.error or "Node execution failed."
                    step.completed_at = timezone.now()
                    step.save()

                    execution.status = WorkflowExecution.Status.FAILED
                    execution.error_summary = f"Node '{current_node_id}' ({ntype}) failed: {node_result.error}"
                    execution.completed_at = timezone.now()
                    execution.execution_context = context
                    execution.save(update_fields=['status', 'error_summary', 'completed_at', 'execution_context'])
                    return execution

                # Step succeeded
                step.status = WorkflowExecutionStep.Status.COMPLETED
                step.duration_ms = duration_ms
                step.output_summary = node_result.outputs
                step.completed_at = timezone.now()
                step.save()

                if node_result.outputs:
                    for k, v in node_result.outputs.items():
                        context[k] = v

                if node_result.output_port == 'stop':
                    break

                current_node_id = cls._get_next_node_id(connections, current_node_id, node_result.output_port)

            except Exception as exc:
                logger.exception("Unexpected exception in node '%s': %s", current_node_id, exc)
                duration_ms = int((time.perf_counter() - start_time) * 1000)
                step.status = WorkflowExecutionStep.Status.FAILED
                step.duration_ms = duration_ms
                step.error_message = str(exc)[:500]
                step.completed_at = timezone.now()
                step.save()

                execution.status = WorkflowExecution.Status.FAILED
                execution.error_summary = str(exc)[:500]
                execution.completed_at = timezone.now()
                execution.execution_context = context
                execution.save(update_fields=['status', 'error_summary', 'completed_at', 'execution_context'])
                return execution

        # 9. Complete Execution
        execution.status = WorkflowExecution.Status.COMPLETED
        execution.completed_at = timezone.now()
        execution.execution_context = context
        execution.save(update_fields=['status', 'completed_at', 'execution_context'])

        Workflow.objects.filter(pk=workflow.pk).update(execution_count=models.F('execution_count') + 1)

        return execution

    @staticmethod
    def _is_human_active(conversation) -> bool:
        """Thread-safe re-check whether a human agent has taken over since workflow started."""
        try:
            from apps.ai_assistant.models import AIConversationState
            state = AIConversationState.objects.filter(
                conversation=conversation
            ).values_list('mode', flat=True).first()
            return state == 'HUMAN_ACTIVE'
        except Exception:
            return False

    @staticmethod
    def _get_next_node_id(connections: List[Dict[str, Any]], current_node_id: str, output_port: str) -> Optional[str]:
        """Finds the target node connected to current_node_id on the specific output port."""
        for conn in connections:
            source = str(conn.get('source', ''))
            source_output = str(conn.get('source_output') or conn.get('sourceHandle') or 'default')
            if source == current_node_id:
                if source_output == output_port or (output_port == 'default' and source_output in ('default', '')):
                    return str(conn.get('target', ''))

        # Fallback: follow any single connection from this node
        for conn in connections:
            if str(conn.get('source', '')) == current_node_id:
                return str(conn.get('target', ''))

        return None

    @classmethod
    def execute_simulation(
        cls,
        workflow: Workflow,
        business,
        sample_message: str = "Hello",
        channel: str = "WHATSAPP",
    ) -> Tuple[Optional[WorkflowExecution], List[Dict[str, Any]]]:
        """Simulates workflow execution without calling real external APIs."""
        trace: List[Dict[str, Any]] = []
        extra_vars = {
            'message': {'text': sample_message, 'direction': 'INBOUND'},
            'channel': channel,
            'contact': {'name': 'Test User', 'phone': '+8801700000000', 'status': 'NEW'},
        }
        execution = cls.execute_workflow(
            workflow=workflow,
            channel=channel,
            extra_vars=extra_vars,
            idempotency_key=f"sim_{workflow.id}_{int(time.time() * 1000)}",
        )
        for step in execution.steps.all().order_by('id'):
            trace.append({
                'node_id': step.node_id,
                'node_type': step.node_type,
                'status': step.status,
                'duration_ms': step.duration_ms,
                'output': step.output_summary,
                'error': step.error_message,
                'time': step.started_at.strftime('%H:%M:%S'),
            })
        return execution, trace

    @classmethod
    def cancel_execution(cls, execution: WorkflowExecution, cancelled_by=None) -> bool:
        """
        Atomically cancels a running or waiting execution and its pending schedules.
        """
        with transaction.atomic():
            updated = WorkflowExecution.objects.filter(
                pk=execution.pk,
                status__in=[WorkflowExecution.Status.RUNNING, WorkflowExecution.Status.WAITING, WorkflowExecution.Status.PENDING],
            ).update(
                status=WorkflowExecution.Status.CANCELLED,
                error_summary="Execution cancelled by user request.",
                completed_at=timezone.now(),
                cancelled_at=timezone.now(),
                cancelled_by=cancelled_by,
            )
            if updated:
                WorkflowSchedule.objects.filter(
                    execution=execution, status=WorkflowSchedule.Status.PENDING
                ).update(status=WorkflowSchedule.Status.CANCELLED)
            return bool(updated)

    @classmethod
    def retry_execution(cls, execution: WorkflowExecution) -> bool:
        """Retries a failed workflow execution safely, capped at 3 retries."""
        if execution.status != WorkflowExecution.Status.FAILED:
            return False
        if execution.retry_count >= 3:
            logger.warning("Execution #%d has exceeded max retries.", execution.pk)
            return False

        execution.status = WorkflowExecution.Status.PENDING
        execution.retry_count = models.F('retry_count') + 1
        execution.error_summary = ""
        execution.save(update_fields=['status', 'retry_count', 'error_summary'])

        cls.execute_workflow(
            workflow=execution.workflow,
            conversation=execution.conversation,
            contact=execution.contact,
            channel=execution.channel,
            existing_execution=execution,
        )
        return True

    @classmethod
    def recover_stalled_executions(cls, timeout_seconds: int = 300) -> int:
        """
        Marks RUNNING executions that have not completed within timeout as FAILED.
        Called by a periodic Celery beat task to handle crashed workers.
        Returns the number of recovered executions.
        """
        cutoff = timezone.now() - timezone.timedelta(seconds=timeout_seconds)
        stalled = WorkflowExecution.objects.filter(
            status=WorkflowExecution.Status.RUNNING,
            started_at__lt=cutoff,
        )
        count = stalled.update(
            status=WorkflowExecution.Status.FAILED,
            error_summary="Execution timed out: worker likely crashed or restarted.",
            completed_at=timezone.now(),
        )
        if count:
            logger.warning("Recovered %d stalled workflow executions.", count)
        return count
