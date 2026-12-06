"""Celery background tasks for subscription renewals, trial expirations, and grace periods."""
from __future__ import annotations

from celery import shared_task


@shared_task(name='apps.subscriptions.tasks.process_subscription_renewals_task')
def process_subscription_renewals_task() -> dict:
    from apps.subscriptions.services.subscription_service import SubscriptionLifecycleService

    return SubscriptionLifecycleService.process_renewals_and_expirations()
