"""Signals for SocialReach AI CRM module.

Uses transaction.on_commit() to ensure events are only dispatched
after a successful database commit — prevents leaking events for
rolled-back transactions.
"""
from __future__ import annotations

import logging
from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from apps.crm.models import Customer, Lead, Payment, Sale

logger = logging.getLogger(__name__)


def _dispatch_crm_event(business_id: int, event_type: str, payload: dict) -> None:
    """Dispatch CRM automation event. Uses Celery in production, sync in ALWAYS_EAGER mode."""
    try:
        from apps.crm.tasks import dispatch_crm_automation_event
        from django.conf import settings
        always_eager = getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False)
        if always_eager:
            dispatch_crm_automation_event(business_id, event_type, payload)
        else:
            try:
                dispatch_crm_automation_event.delay(business_id, event_type, payload)
            except Exception:
                dispatch_crm_automation_event(business_id, event_type, payload)
    except Exception as exc:
        logger.warning(
            'CRM automation dispatch failed: event=%s business=%s error=%s',
            event_type, business_id, exc
        )


@receiver(post_save, sender=Customer)
def on_customer_post_save(sender, instance: Customer, created: bool, **kwargs):
    """Trigger automation after a customer is created — dispatched after DB commit."""
    if not created:
        return
    payload = {
        'customer_id': instance.id,
        'customer_name': getattr(instance, 'name', '') or getattr(instance, 'full_name', ''),
        'email': instance.email or '',
        'phone': getattr(instance, 'phone', '') or getattr(instance, 'phone_number', '') or '',
        'company_name': getattr(instance, 'company_name', '') or '',
        'business_id': instance.business_id,
    }
    transaction.on_commit(
        lambda: _dispatch_crm_event(instance.business_id, 'CUSTOMER_CREATED', payload)
    )


@receiver(pre_save, sender=Lead)
def on_lead_pre_save(sender, instance: Lead, **kwargs):
    """Track initial stage for stage transition detection."""
    if instance.pk:
        try:
            prev = Lead.objects.only('stage_id').get(pk=instance.pk)
            instance._prev_stage_id = prev.stage_id
        except Lead.DoesNotExist:
            instance._prev_stage_id = None
    else:
        instance._prev_stage_id = None


@receiver(post_save, sender=Lead)
def on_lead_post_save(sender, instance: Lead, created: bool, **kwargs):
    """Trigger automation after a lead is created or stage changes — dispatched after DB commit."""
    if created:
        payload = {
            'lead_id': instance.id,
            'lead_name': getattr(instance, 'name', '') or getattr(instance, 'title', ''),
            'email': instance.email or '',
            'phone': getattr(instance, 'phone', '') or getattr(instance, 'phone_number', '') or '',
            'company': instance.company_name or '',
            'source': instance.source.name if instance.source else None,
            'stage': instance.stage.name if instance.stage else None,
            'stage_id': instance.stage_id,
            'estimated_value': str(instance.estimated_value) if instance.estimated_value else '0',
            'business_id': instance.business_id,
        }
        transaction.on_commit(
            lambda: _dispatch_crm_event(instance.business_id, 'LEAD_CREATED', payload)
        )
    else:
        prev_stage_id = getattr(instance, '_prev_stage_id', None)
        if prev_stage_id is not None and prev_stage_id != instance.stage_id:
            payload = {
                'lead_id': instance.id,
                'lead_name': getattr(instance, 'name', '') or getattr(instance, 'title', ''),
                'previous_stage_id': prev_stage_id,
                'stage_id': instance.stage_id,
                'stage': instance.stage.name if instance.stage else None,
                'business_id': instance.business_id,
            }
            transaction.on_commit(
                lambda: _dispatch_crm_event(instance.business_id, 'LEAD_STAGE_CHANGED', payload)
            )


@receiver(pre_save, sender=Sale)
def on_sale_pre_save(sender, instance: Sale, **kwargs):
    """Track initial status for completion detection."""
    if instance.pk:
        try:
            prev = Sale.objects.only('status').get(pk=instance.pk)
            instance._prev_status = prev.status
        except Sale.DoesNotExist:
            instance._prev_status = None
    else:
        instance._prev_status = None


@receiver(post_save, sender=Sale)
def on_sale_post_save(sender, instance: Sale, created: bool, **kwargs):
    """Trigger automation after sale is completed — dispatched after DB commit."""
    prev_status = getattr(instance, '_prev_status', None)
    is_completed_transition = (
        (created and instance.status == Sale.Status.COMPLETED) or
        (not created and prev_status != Sale.Status.COMPLETED and instance.status == Sale.Status.COMPLETED)
    )
    if is_completed_transition:
        payload = {
            'sale_id': instance.id,
            'sale_number': instance.sale_number,
            'customer_id': instance.customer_id,
            'total_amount': str(instance.total_amount),
            'status': instance.status,
            'business_id': instance.business_id,
        }
        transaction.on_commit(
            lambda: _dispatch_crm_event(instance.business_id, 'SALE_COMPLETED', payload)
        )


@receiver(post_save, sender=Payment)
def on_payment_post_save(sender, instance: Payment, created: bool, **kwargs):
    """Dispatch event when a payment is recorded — after DB commit."""
    if not created:
        return
    payload = {
        'payment_id': instance.id,
        'payment_number': instance.payment_number,
        'amount': str(instance.amount),
        'method': instance.payment_method,
        'customer_id': instance.customer_id,
        'sale_id': instance.sale_id,
        'invoice_id': instance.invoice_id,
        'business_id': instance.business_id,
    }
    transaction.on_commit(
        lambda: _dispatch_crm_event(instance.business_id, 'PAYMENT_RECEIVED', payload)
    )
