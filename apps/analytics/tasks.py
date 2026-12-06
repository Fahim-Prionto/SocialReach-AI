"""Celery tasks for daily analytics snapshots and asynchronous report exports."""
from __future__ import annotations

from celery import shared_task
from django.utils import timezone


@shared_task(name='apps.analytics.tasks.compute_daily_analytics_snapshots_task')
def compute_daily_analytics_snapshots_task(business_id: int | None = None) -> dict:
    from apps.analytics.models import AnalyticsDailySnapshot
    from apps.analytics.services.bi_service import BusinessIntelligenceService
    from apps.analytics.services.date_utils import resolve_date_window
    from apps.businesses.models import Business
    from apps.businesses.schema_manager import tenant_schema_context

    qs = Business.objects.filter(is_active=True, schema_provisioned=True).exclude(status__in=['REJECTED', 'SUSPENDED'])
    if business_id:
        qs = qs.filter(pk=business_id)

    computed = 0
    for biz in list(qs):
        with tenant_schema_context(biz):
            window = resolve_date_window(biz, preset='today')
            overview = BusinessIntelligenceService.get_overview_metrics(biz, window, use_cache=False)
            serializable = {k: (str(v) if hasattr(v, 'quantize') else v) for k, v in overview.items()}
            AnalyticsDailySnapshot.objects.update_or_create(
                business=biz,
                snapshot_date=window.start_date,
                defaults={'metrics_data': serializable, 'computed_at': timezone.now()},
            )
            computed += 1
    return {'snapshots_computed': computed}


@shared_task(name='apps.analytics.tasks.run_analytics_export_job_task')
def run_analytics_export_job_task(job_id: int) -> dict:
    from apps.analytics.models import AnalyticsExportJob
    from apps.analytics.services.export_service import AnalyticsExportService

    job = AnalyticsExportJob.objects.select_related('business', 'requested_by', 'report').get(pk=job_id)
    finished = AnalyticsExportService.execute_export_job(job)
    return {'job_id': finished.id, 'status': finished.status, 'row_count': finished.row_count}
