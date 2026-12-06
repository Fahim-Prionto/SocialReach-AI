"""
Tenant-Isolated Analytics Export Service (CSV, Excel XLSX, PDF).
Writes generated files to private tenant-scoped paths under MEDIA_ROOT/analytics_exports/<business_id>/,
issues time-limited download tokens, and logs all export requests and downloads.
"""
from __future__ import annotations

import csv
import os
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, Optional

from django.conf import settings
from django.utils import timezone

from apps.analytics.models import AnalyticsAuditLog, AnalyticsExportJob, CustomReport
from apps.analytics.services.bi_service import BusinessIntelligenceService
from apps.analytics.services.custom_report_service import CustomReportService
from apps.analytics.services.date_utils import resolve_date_window


EXPORT_EXPIRY_HOURS = 24


class AnalyticsExportService:
    """Generates CSV, XLSX, and PDF exports safely within tenant scope."""

    @staticmethod
    def _export_dir(business_id: int) -> str:
        media_root = str(getattr(settings, 'MEDIA_ROOT', '') or 'media')
        path = os.path.join(media_root, 'analytics_exports', str(business_id))
        os.makedirs(path, exist_ok=True)
        return path

    @staticmethod
    def _stringify(val: Any) -> str:
        if val is None:
            return 'Unavailable'
        if isinstance(val, Decimal):
            return f"{val:.2f}"
        return str(val)

    @classmethod
    def _collect_rows(cls, business, module: str, filters: dict[str, Any], actor=None, report: Optional[CustomReport] = None) -> tuple[list[str], list[list[str]]]:
        if report is not None:
            result = CustomReportService.execute_report(report, actor=actor)
            rows_dicts = result['rows']
            if not rows_dicts:
                return ['Metric', 'Value'], []
            headers = list(rows_dicts[0].keys())
            rows = [[cls._stringify(r.get(h)) for h in headers] for r in rows_dicts]
            return headers, rows

        preset = filters.get('preset', 'last_30_days')
        window = resolve_date_window(business, preset=preset)
        mod = (module or 'overview').lower()

        if mod == 'inbox':
            data = BusinessIntelligenceService.get_inbox_analytics(business, window, use_cache=False)
        elif mod == 'ai':
            data = BusinessIntelligenceService.get_ai_analytics(business, window, use_cache=False)
        elif mod == 'campaigns':
            data = BusinessIntelligenceService.get_campaign_analytics(business, window, use_cache=False)
        elif mod == 'crm':
            data = BusinessIntelligenceService.get_crm_analytics(business, window, use_cache=False)
        elif mod == 'automation':
            data = BusinessIntelligenceService.get_automation_analytics(business, window, use_cache=False)
        elif mod == 'social':
            raw = BusinessIntelligenceService.get_social_media_analytics(business, window, use_cache=False)
            data = {**raw.get('local_metrics', {}), **raw.get('provider_metrics', {})}
        elif mod == 'team':
            team_rows = BusinessIntelligenceService.get_team_performance(
                business, window, viewing_user=actor, can_view_all=True, use_cache=False
            )
            if not team_rows:
                return ['Team Member', 'Role', 'Conversations', 'Leads', 'Sales Revenue'], []
            headers = list(team_rows[0].keys())
            return headers, [[cls._stringify(r.get(h)) for h in headers] for r in team_rows]
        else:
            data = BusinessIntelligenceService.get_overview_metrics(business, window, use_cache=False)

        rows = []
        for k, v in data.items():
            if isinstance(v, (list, dict)):
                continue
            rows.append([k, cls._stringify(v)])
        return ['Metric', 'Value'], rows

    @classmethod
    def create_and_run_export(
        cls,
        *,
        business,
        requested_by,
        module: str,
        export_format: str,
        filters: Optional[dict[str, Any]] = None,
        report: Optional[CustomReport] = None,
    ) -> AnalyticsExportJob:
        fmt = (export_format or 'CSV').upper()
        if fmt not in AnalyticsExportJob.ExportFormat.values:
            fmt = AnalyticsExportJob.ExportFormat.CSV

        job = AnalyticsExportJob.objects.create(
            business=business,
            requested_by=requested_by,
            report=report,
            module=module or 'overview',
            export_format=fmt,
            status=AnalyticsExportJob.Status.PENDING,
            filters_snapshot=filters or {},
            download_token=uuid.uuid4().hex,
        )
        AnalyticsAuditLog.objects.create(
            business=business,
            actor=requested_by,
            action=AnalyticsAuditLog.Action.EXPORT_REQUESTED,
            details={'job_id': job.id, 'module': job.module, 'format': fmt},
        )
        return cls.execute_export_job(job)

    @classmethod
    def execute_export_job(cls, job: AnalyticsExportJob) -> AnalyticsExportJob:
        job.status = AnalyticsExportJob.Status.PROCESSING
        job.save(update_fields=['status'])

        try:
            headers, rows = cls._collect_rows(
                job.business,
                job.module,
                job.filters_snapshot or {},
                actor=job.requested_by,
                report=job.report,
            )
            ext = job.export_format.lower()
            filename = f"{uuid.uuid4().hex}.{ext}"
            rel_path = os.path.join('analytics_exports', str(job.business_id), filename)
            abs_path = os.path.join(cls._export_dir(job.business_id), filename)

            if job.export_format == AnalyticsExportJob.ExportFormat.CSV:
                with open(abs_path, 'w', newline='', encoding='utf-8') as fh:
                    writer = csv.writer(fh)
                    writer.writerow(headers)
                    writer.writerows(rows)

            elif job.export_format == AnalyticsExportJob.ExportFormat.XLSX:
                from openpyxl import Workbook
                wb = Workbook()
                ws = wb.active
                ws.title = (job.module or 'Report')[:31]
                ws.append(headers)
                for row in rows:
                    ws.append(row)
                wb.save(abs_path)

            elif job.export_format == AnalyticsExportJob.ExportFormat.PDF:
                from reportlab.lib.pagesizes import letter
                from reportlab.pdfgen import canvas
                c = canvas.Canvas(abs_path, pagesize=letter)
                width, height = letter
                y = height - 45
                c.setFont('Helvetica-Bold', 13)
                c.drawString(40, y, f"SocialReach AI — {job.business.name} ({job.module.upper()} Report)")
                y -= 20
                c.setFont('Helvetica', 9)
                c.drawString(40, y, f"Generated: {timezone.now().strftime('%Y-%m-%d %H:%M UTC')}")
                y -= 24
                c.setFont('Helvetica-Bold', 9)
                c.drawString(40, y, " | ".join(headers)[:110])
                y -= 16
                c.setFont('Helvetica', 9)
                for row in rows:
                    if y < 50:
                        c.showPage()
                        y = height - 45
                        c.setFont('Helvetica', 9)
                    line = " | ".join(row)[:115]
                    c.drawString(40, y, line)
                    y -= 14
                c.save()

            now = timezone.now()
            job.status = AnalyticsExportJob.Status.COMPLETED
            job.file_path = rel_path
            job.row_count = len(rows)
            job.completed_at = now
            job.expires_at = now + timedelta(hours=EXPORT_EXPIRY_HOURS)
            job.save()
        except Exception as exc:
            job.status = AnalyticsExportJob.Status.FAILED
            job.error_message = str(exc)
            job.completed_at = timezone.now()
            job.save()
            AnalyticsAuditLog.objects.create(
                business=job.business,
                actor=job.requested_by,
                action=AnalyticsAuditLog.Action.EXPORT_FAILED,
                details={'job_id': job.id, 'error': str(exc)},
            )
        return job
