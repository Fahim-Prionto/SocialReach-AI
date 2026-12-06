"""
Celery background tasks & Beat maintenance jobs for Content Studio & Social Media Scheduler.
"""
from __future__ import annotations

import logging
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='apps.content_studio.tasks.publish_scheduled_post_task')
def publish_scheduled_post_task(target_id: int, processing_token: str) -> dict:
    """Dispatches a single claimed SocialPostTarget safely with token verification."""
    from apps.content_studio.services.publishing_service import SocialPublishingService

    return SocialPublishingService.dispatch_claimed_target(
        target_id=target_id,
        processing_token=processing_token,
    )


@shared_task(name='apps.content_studio.tasks.check_scheduled_posts_task')
def check_scheduled_posts_task(limit: int = 25) -> dict:
    """
    Periodic Celery Beat task (every minute):
    Atomically claims due SCHEDULED/retryable targets using PostgreSQL FOR UPDATE SKIP LOCKED
    and dispatches each claimed target.
    """
    from django.conf import settings
    from apps.content_studio.services.publishing_service import SocialPublishingService

    claimed = SocialPublishingService.claim_due_targets(limit=limit, worker_id='celery-beat-scheduler')
    dispatched = 0
    eager = getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False)

    for target_id, token in claimed:
        if eager:
            publish_scheduled_post_task(target_id, token)
            dispatched += 1
        else:
            try:
                publish_scheduled_post_task.delay(target_id, token)
                dispatched += 1
            except Exception as exc:
                logger.error(
                    "Celery/Redis broker dispatch failed for target_id=%s (%s); falling back to inline dispatch.",
                    target_id,
                    exc,
                )
                publish_scheduled_post_task(target_id, token)
                dispatched += 1

    return {'claimed': len(claimed), 'dispatched': dispatched}


@shared_task(name='apps.content_studio.tasks.recover_stalled_publishing_targets_task')
def recover_stalled_publishing_targets_task() -> dict:
    """
    Periodic Celery Beat task (every 5 minutes):
    Reclaims targets whose worker lease expired (excluding UNKNOWN ambiguous timeouts).
    """
    from apps.content_studio.services.publishing_service import SocialPublishingService

    return SocialPublishingService.recover_stalled_targets()


@shared_task(name='apps.content_studio.tasks.sync_content_insights_task')
def sync_content_insights_task(business_id: int | None = None, days: int = 14) -> dict:
    """
    Periodic Celery Beat task:
    Refreshes recent published post insights from Meta Graph API.
    """
    from apps.businesses.models import Business
    from apps.content_studio.services.analytics_service import ContentAnalyticsService

    qs = Business.objects.filter(is_active=True).exclude(status__in=['REJECTED', 'SUSPENDED'])
    if business_id:
        qs = qs.filter(pk=business_id)

    total_synced = 0
    total_unavailable = 0
    for biz in qs:
        res = ContentAnalyticsService.refresh_business_insights(biz, days=days, limit=25)
        total_synced += res['synced']
        total_unavailable += res['unavailable']

    return {'synced': total_synced, 'unavailable': total_unavailable}


@shared_task(name='apps.content_studio.tasks.dispatch_content_automation_task')
def dispatch_content_automation_task(business_id: int, event_type: str, payload: dict | None = None) -> dict:
    """Triggers matching active Automation workflows when Content Studio lifecycle events fire."""
    from apps.automation.models import Workflow
    from apps.automation.services.workflow_executor import WorkflowExecutionEngine
    from apps.businesses.models import Business

    try:
        business = Business.objects.get(pk=business_id)
    except Business.DoesNotExist:
        return {'status': 'business_not_found'}

    active_workflows = Workflow.objects.filter(
        business=business,
        status=Workflow.Status.ACTIVE,
        is_template=False,
    )

    matched = 0
    for wf in active_workflows:
        wf_trigger = (wf.trigger_type or '').strip()
        if wf_trigger == event_type or wf_trigger.lower() == f"trigger.{event_type.lower()}":
            try:
                engine = WorkflowExecutionEngine(workflow=wf)
                engine.execute(trigger_payload=payload or {})
                matched += 1
            except Exception as exc:
                logger.warning("Workflow #%d failed on Content Studio event %s: %s", wf.id, event_type, exc)

    return {'event_type': event_type, 'workflows_triggered': matched}
