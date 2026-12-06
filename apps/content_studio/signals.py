"""Signal handlers for Content Studio automation triggers."""
from __future__ import annotations

import logging
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from apps.content_studio.models import SocialPost

logger = logging.getLogger(__name__)


def dispatch_content_automation_event(business_id: int, event_type: str, payload: dict) -> None:
    try:
        from apps.content_studio.tasks import dispatch_content_automation_task
        from django.conf import settings
        if getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False):
            dispatch_content_automation_task(business_id, event_type, payload)
        else:
            try:
                dispatch_content_automation_task.delay(business_id, event_type, payload)
            except Exception:
                dispatch_content_automation_task(business_id, event_type, payload)
    except Exception as exc:
        logger.warning("Content Studio automation dispatch failed: event=%s biz=%s err=%s", event_type, business_id, exc)


@receiver(pre_save, sender=SocialPost)
def on_social_post_pre_save(sender, instance: SocialPost, **kwargs):
    if instance.pk:
        try:
            instance._prev_status = SocialPost.objects.only('status').get(pk=instance.pk).status
        except SocialPost.DoesNotExist:
            instance._prev_status = None
    else:
        instance._prev_status = None


@receiver(post_save, sender=SocialPost)
def on_social_post_post_save(sender, instance: SocialPost, created: bool, **kwargs):
    prev_status = getattr(instance, '_prev_status', None)
    trigger_map = {
        SocialPost.Status.PENDING_APPROVAL: 'CONTENT_SUBMITTED',
        SocialPost.Status.APPROVED: 'CONTENT_APPROVED',
        SocialPost.Status.REJECTED: 'CONTENT_REJECTED',
        SocialPost.Status.SCHEDULED: 'CONTENT_SCHEDULED',
        SocialPost.Status.PUBLISHED: 'CONTENT_PUBLISHED',
        SocialPost.Status.FAILED: 'CONTENT_FAILED',
        SocialPost.Status.CANCELLED: 'CONTENT_CANCELLED',
    }
    if created:
        transaction.on_commit(
            lambda: dispatch_content_automation_event(
                instance.business_id,
                'CONTENT_CREATED',
                {'post_id': instance.id, 'title': instance.title},
            )
        )
    elif instance.status != prev_status and instance.status in trigger_map:
        ev = trigger_map[instance.status]
        transaction.on_commit(
            lambda: dispatch_content_automation_event(
                instance.business_id,
                ev,
                {'post_id': instance.id, 'title': instance.title, 'status': instance.status},
            )
        )
