"""Views for Advanced Analytics & Business Intelligence."""
from __future__ import annotations

import json
import os
from datetime import date

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required, get_current_business
from apps.analytics.models import AnalyticsAuditLog, AnalyticsExportJob, CustomReport
from apps.analytics.permissions import (
    can_export_analytics,
    can_manage_custom_reports,
    can_view_all_team_performance,
    can_view_analytics,
)
from apps.analytics.services import (
    ALLOWLISTED_SOURCES,
    AnalyticsExportService,
    BusinessIntelligenceService,
    CustomReportService,
    DATE_PRESETS,
    resolve_date_window,
)
from apps.businesses.models import BusinessMembership


def _get_biz(request):
    return get_current_business(request)


def _forbidden(msg: str = "You do not have permission to access this analytics resource."):
    return HttpResponseForbidden(msg)


def _parse_window(request, business):
    preset = request.GET.get('preset', 'last_30_days').strip()
    raw_from = request.GET.get('date_from', '').strip()
    raw_to = request.GET.get('date_to', '').strip()
    d_from = None
    d_to = None
    try:
        if raw_from:
            d_from = date.fromisoformat(raw_from)
        if raw_to:
            d_to = date.fromisoformat(raw_to)
    except ValueError:
        d_from = d_to = None
    return resolve_date_window(business, preset=preset, date_from=d_from, date_to=d_to)


def _base_context(request, business, window, active_tab: str) -> dict:
    return {
        'business': business,
        'window': window,
        'presets': DATE_PRESETS,
        'active_tab': active_tab,
        'can_export': can_export_analytics(request, business),
        'can_manage_reports': can_manage_custom_reports(request, business),
    }


@login_required
@business_access_required
def overview_view(request):
    business = _get_biz(request)
    if not business:
        return redirect('business_select')
    if not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    overview = BusinessIntelligenceService.get_overview_metrics(business, window)
    ctx = _base_context(request, business, window, 'overview')
    ctx['overview'] = overview
    return render(request, 'analytics/overview.html', ctx)


@login_required
@business_access_required
def customers_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    stats = BusinessIntelligenceService.get_customer_analytics(business, window)
    ctx = _base_context(request, business, window, 'customers')
    ctx['stats'] = stats
    ctx['growth_json'] = json.dumps(stats['daily_growth'])
    return render(request, 'analytics/customers.html', ctx)


@login_required
@business_access_required
def inbox_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    channel = request.GET.get('channel', '').strip()
    status = request.GET.get('status', '').strip()
    assigned_raw = request.GET.get('assigned_to', '').strip()
    assigned_to_id = int(assigned_raw) if assigned_raw.isdigit() else None

    stats = BusinessIntelligenceService.get_inbox_analytics(
        business, window, channel=channel, assigned_to_id=assigned_to_id, status=status
    )
    members = BusinessMembership.objects.filter(
        business=business, status=BusinessMembership.Status.ACTIVE
    ).select_related('user')

    ctx = _base_context(request, business, window, 'inbox')
    ctx.update({
        'stats': stats,
        'members': members,
        'channel_filter': channel,
        'status_filter': status,
        'assigned_filter': assigned_to_id,
        'trends_json': json.dumps(stats['daily_trends']),
        'hours_json': json.dumps(stats['peak_hours']),
    })
    return render(request, 'analytics/inbox.html', ctx)


@login_required
@business_access_required
def ai_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    stats = BusinessIntelligenceService.get_ai_analytics(business, window)
    ctx = _base_context(request, business, window, 'ai')
    ctx['stats'] = stats
    ctx['usage_json'] = json.dumps(stats['usage_by_date'])
    return render(request, 'analytics/ai.html', ctx)


@login_required
@business_access_required
def campaigns_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    stats = BusinessIntelligenceService.get_campaign_analytics(business, window)
    ctx = _base_context(request, business, window, 'campaigns')
    ctx['stats'] = stats
    return render(request, 'analytics/campaigns.html', ctx)


@login_required
@business_access_required
def crm_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    stats = BusinessIntelligenceService.get_crm_analytics(business, window)
    ctx = _base_context(request, business, window, 'crm')
    ctx['stats'] = stats
    ctx['monthly_json'] = json.dumps(stats['monthly_revenue'])
    return render(request, 'analytics/crm.html', ctx)


@login_required
@business_access_required
def automation_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    stats = BusinessIntelligenceService.get_automation_analytics(business, window)
    ctx = _base_context(request, business, window, 'automation')
    ctx['stats'] = stats
    return render(request, 'analytics/automation.html', ctx)


@login_required
@business_access_required
def social_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    platform = request.GET.get('platform', '').strip()
    stats = BusinessIntelligenceService.get_social_media_analytics(business, window, platform=platform)
    ctx = _base_context(request, business, window, 'social')
    ctx['stats'] = stats
    ctx['platform_filter'] = platform
    return render(request, 'analytics/social.html', ctx)


@login_required
@business_access_required
def team_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    view_all = can_view_all_team_performance(request, business)
    rows = BusinessIntelligenceService.get_team_performance(
        business, window, viewing_user=request.user, can_view_all=view_all
    )
    ctx = _base_context(request, business, window, 'team')
    ctx['team_rows'] = rows
    ctx['can_view_all'] = view_all
    return render(request, 'analytics/team.html', ctx)


@login_required
@business_access_required
def custom_reports_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    reports = CustomReport.objects.filter(business=business).filter(
        Q(visibility=CustomReport.Visibility.TEAM) | Q(created_by=request.user)
    ).select_related('created_by')

    ctx = _base_context(request, business, window, 'reports')
    ctx['reports'] = reports
    ctx['sources_json'] = json.dumps({
        k: {'label': v['label'], 'metrics': v['metrics'], 'filters': v['filters'], 'group_by': v['group_by']}
        for k, v in ALLOWLISTED_SOURCES.items()
    })
    ctx['sources'] = ALLOWLISTED_SOURCES
    return render(request, 'analytics/custom_reports.html', ctx)


@login_required
@business_access_required
@require_POST
def custom_report_create_view(request):
    business = _get_biz(request)
    if not business or not can_manage_custom_reports(request, business):
        return _forbidden()

    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, "Report name is required.")
        return redirect('analytics_custom_reports')

    data_source = request.POST.get('data_source', '').strip()
    metrics = request.POST.getlist('metrics')
    if not metrics and request.POST.get('metrics_csv'):
        metrics = [m.strip() for m in request.POST['metrics_csv'].split(',') if m.strip()]

    try:
        validated = CustomReportService.validate_config(
            data_source=data_source,
            selected_metrics=metrics,
            group_by=request.POST.get('group_by', '').strip(),
            sort_by=request.POST.get('sort_by', '').strip(),
            sort_direction=request.POST.get('sort_direction', 'desc').strip(),
        )
        rep = CustomReport.objects.create(
            business=business,
            name=name[:200],
            description=request.POST.get('description', '').strip(),
            data_source=validated['data_source'],
            selected_metrics=validated['selected_metrics'],
            filters=validated['filters'],
            date_preset=request.POST.get('date_preset', 'last_30_days').strip() or 'last_30_days',
            group_by=validated['group_by'],
            sort_by=validated['sort_by'],
            sort_direction=validated['sort_direction'],
            visibility=request.POST.get('visibility', CustomReport.Visibility.TEAM),
            created_by=request.user,
        )
        AnalyticsAuditLog.objects.create(
            business=business,
            actor=request.user,
            action=AnalyticsAuditLog.Action.REPORT_CREATED,
            details={'report_id': rep.id, 'name': rep.name, 'data_source': rep.data_source},
        )
        messages.success(request, f"Created custom report '{rep.name}'.")
        return redirect('analytics_custom_report_run', pk=rep.pk)
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
        return redirect('analytics_custom_reports')


@login_required
@business_access_required
def custom_report_run_view(request, pk: int):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    report = get_object_or_404(CustomReport, pk=pk, business=business)
    if report.visibility == CustomReport.Visibility.PRIVATE and report.created_by_id != request.user.id:
        return _forbidden("This report is private to its creator.")

    result = CustomReportService.execute_report(report, actor=request.user)
    ctx = _base_context(request, business, result['window'], 'reports')
    ctx['report'] = report
    ctx['result'] = result
    return render(request, 'analytics/custom_report_detail.html', ctx)


@login_required
@business_access_required
@require_POST
def custom_report_delete_view(request, pk: int):
    business = _get_biz(request)
    if not business or not can_manage_custom_reports(request, business):
        return _forbidden()
    report = get_object_or_404(CustomReport, pk=pk, business=business)
    if report.visibility == CustomReport.Visibility.PRIVATE and report.created_by_id != request.user.id:
        return _forbidden()
    AnalyticsAuditLog.objects.create(
        business=business,
        actor=request.user,
        action=AnalyticsAuditLog.Action.REPORT_DELETED,
        details={'report_id': report.id, 'name': report.name},
    )
    report.delete()
    messages.success(request, "Custom report deleted.")
    return redirect('analytics_custom_reports')


@login_required
@business_access_required
def exports_view(request):
    business = _get_biz(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    window = _parse_window(request, business)
    jobs = AnalyticsExportJob.objects.filter(business=business).select_related('requested_by', 'report')[:50]
    reports = CustomReport.objects.filter(business=business).filter(
        Q(visibility=CustomReport.Visibility.TEAM) | Q(created_by=request.user)
    )
    ctx = _base_context(request, business, window, 'exports')
    ctx['jobs'] = jobs
    ctx['reports'] = reports
    return render(request, 'analytics/exports.html', ctx)


@login_required
@business_access_required
@require_POST
def export_create_view(request):
    business = _get_biz(request)
    if not business or not can_export_analytics(request, business):
        return _forbidden("You do not have permission to export analytics data.")

    module = request.POST.get('module', 'overview').strip()
    export_format = request.POST.get('export_format', 'CSV').strip().upper()
    preset = request.POST.get('preset', 'last_30_days').strip()
    report = None
    report_id = request.POST.get('report_id', '').strip()
    if report_id.isdigit():
        report = get_object_or_404(CustomReport, pk=int(report_id), business=business)
        module = 'custom_report'

    job = AnalyticsExportService.create_and_run_export(
        business=business,
        requested_by=request.user,
        module=module,
        export_format=export_format,
        filters={'preset': preset},
        report=report,
    )
    if job.status == AnalyticsExportJob.Status.COMPLETED:
        messages.success(request, f"{job.export_format} export generated ({job.row_count} rows).")
    else:
        messages.error(request, f"Export failed: {job.error_message}")
    return redirect('analytics_exports')


@login_required
@business_access_required
def export_download_view(request, token: str):
    business = _get_biz(request)
    if not business or not can_export_analytics(request, business):
        return _forbidden("You do not have permission to download analytics exports.")

    job = get_object_or_404(AnalyticsExportJob, download_token=token, business=business)
    if job.status != AnalyticsExportJob.Status.COMPLETED or not job.file_path:
        raise Http404("Export file is not available.")
    if job.is_expired:
        return HttpResponseForbidden("This export download link has expired.")

    media_root = str(getattr(settings, 'MEDIA_ROOT', '') or 'media')
    abs_path = os.path.abspath(os.path.join(media_root, job.file_path))
    expected_prefix = os.path.abspath(os.path.join(media_root, 'analytics_exports', str(business.id)))
    if not abs_path.startswith(expected_prefix) or not os.path.exists(abs_path):
        raise Http404("Export file not found.")

    AnalyticsAuditLog.objects.create(
        business=business,
        actor=request.user,
        action=AnalyticsAuditLog.Action.EXPORT_DOWNLOADED,
        details={'job_id': job.id, 'format': job.export_format},
    )
    content_types = {
        'CSV': 'text/csv; charset=utf-8',
        'XLSX': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'PDF': 'application/pdf',
    }
    resp = FileResponse(
        open(abs_path, 'rb'),
        content_type=content_types.get(job.export_format, 'application/octet-stream'),
    )
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Content-Disposition'] = f'attachment; filename="analytics_{job.module}_{job.id}.{job.export_format.lower()}"'
    return resp
