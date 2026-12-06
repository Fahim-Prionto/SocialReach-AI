"""
Controlled Custom Report Query Builder.
Strictly allowlists data sources, metrics, filters, groupings, and sort fields.
Never accepts or executes arbitrary SQL.
"""
from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.analytics.models import AnalyticsAuditLog, CustomReport
from apps.analytics.services.bi_service import BusinessIntelligenceService
from apps.analytics.services.date_utils import resolve_date_window


ALLOWLISTED_SOURCES: dict[str, dict[str, Any]] = {
    CustomReport.DataSource.OVERVIEW: {
        'label': 'Business Overview',
        'metrics': [
            'total_customers', 'new_customers', 'total_conversations', 'active_conversations',
            'total_messages', 'avg_first_response_minutes', 'ai_handled_conversations',
            'human_handled_conversations', 'leads_generated', 'leads_converted',
            'total_sales_count', 'booked_sales', 'net_collected_revenue',
            'outstanding_payments', 'campaign_accepted', 'published_social_posts',
        ],
        'filters': [],
        'group_by': [],
    },
    CustomReport.DataSource.INBOX: {
        'label': 'Unified Inbox',
        'metrics': [
            'total_conversations', 'open_conversations', 'resolved_conversations',
            'closed_conversations', 'unassigned_conversations', 'incoming_messages',
            'outgoing_messages', 'avg_first_response_minutes', 'avg_resolution_hours',
        ],
        'filters': ['channel', 'status'],
        'group_by': ['channel_type', 'date'],
    },
    CustomReport.DataSource.AI: {
        'label': 'AI Intelligence',
        'metrics': [
            'total_calls', 'failed_calls', 'failure_rate', 'ai_generated_replies',
            'ai_assisted_replies', 'ai_handled_conversations', 'human_handoffs',
            'feedback_helpful', 'feedback_unhelpful', 'total_tokens', 'estimated_cost_usd',
        ],
        'filters': [],
        'group_by': ['model', 'date'],
    },
    CustomReport.DataSource.CAMPAIGNS: {
        'label': 'Campaigns',
        'metrics': [
            'total_campaigns', 'completed_campaigns', 'eligible_recipients',
            'accepted_messages', 'delivered_messages', 'read_messages',
            'failed_messages', 'opt_outs', 'active_suppressions',
            'conversion_count', 'conversion_revenue',
        ],
        'filters': [],
        'group_by': [],
    },
    CustomReport.DataSource.CRM_SALES: {
        'label': 'CRM & Sales',
        'metrics': [
            'total_customers', 'new_customers', 'new_leads', 'converted_leads',
            'conversion_rate', 'total_sales_count', 'gross_sales', 'net_sales',
            'booked_sales', 'invoiced_amount', 'collected_cash', 'refunds_reversals',
            'net_collected', 'outstanding_receivables',
        ],
        'filters': [],
        'group_by': ['salesperson', 'source'],
    },
    CustomReport.DataSource.AUTOMATION: {
        'label': 'Automation Workflows',
        'metrics': [
            'total_workflows', 'active_workflows', 'paused_workflows',
            'total_executions', 'successful_executions', 'failed_executions',
            'pending_executions', 'avg_execution_seconds', 'human_handoffs',
        ],
        'filters': [],
        'group_by': ['workflow'],
    },
    CustomReport.DataSource.CONTENT_STUDIO: {
        'label': 'Social Media / Content Studio',
        'metrics': [
            'total_posts', 'published_targets', 'failed_targets', 'scheduled_targets',
            'total_reach', 'total_engagement', 'total_likes', 'total_comments',
            'total_shares', 'total_video_views',
        ],
        'filters': ['platform'],
        'group_by': ['platform'],
    },
    CustomReport.DataSource.TEAM: {
        'label': 'Team Performance',
        'metrics': [
            'conversations_assigned', 'conversations_resolved', 'leads_assigned',
            'leads_converted', 'sales_count', 'sales_revenue',
            'followups_completed', 'followups_overdue',
        ],
        'filters': [],
        'group_by': ['team_member'],
    },
}


class CustomReportService:
    """Validates and executes allowlisted custom reports."""

    @classmethod
    def validate_config(
        cls,
        *,
        data_source: str,
        selected_metrics: list[str],
        filters: dict[str, Any] | None = None,
        group_by: str = '',
        sort_by: str = '',
        sort_direction: str = 'desc',
    ) -> dict[str, Any]:
        spec = ALLOWLISTED_SOURCES.get(data_source)
        if not spec:
            raise ValidationError(f"Unsupported report data source: '{data_source}'.")

        allowed_metrics = set(spec['metrics'])
        clean_metrics = [m for m in (selected_metrics or []) if m in allowed_metrics]
        if not clean_metrics:
            raise ValidationError("Select at least one valid metric for this data source.")

        invalid_metrics = [m for m in (selected_metrics or []) if m not in allowed_metrics]
        if invalid_metrics:
            raise ValidationError(f"Disallowed metrics requested: {', '.join(invalid_metrics)}")

        clean_filters: dict[str, Any] = {}
        allowed_filters = set(spec['filters'])
        for k, v in (filters or {}).items():
            if k not in allowed_filters:
                raise ValidationError(f"Disallowed filter field: '{k}'.")
            if v not in (None, ''):
                clean_filters[k] = str(v)[:100]

        if group_by and group_by not in spec['group_by']:
            raise ValidationError(f"Disallowed group_by field: '{group_by}'.")

        if sort_by and sort_by not in clean_metrics and sort_by not in ('name', 'date'):
            raise ValidationError(f"Disallowed sort_by field: '{sort_by}'.")

        clean_dir = 'asc' if str(sort_direction).lower() == 'asc' else 'desc'

        return {
            'data_source': data_source,
            'selected_metrics': clean_metrics,
            'filters': clean_filters,
            'group_by': group_by,
            'sort_by': sort_by,
            'sort_direction': clean_dir,
        }

    @classmethod
    def execute_report(cls, report: CustomReport, actor=None) -> dict[str, Any]:
        validated = cls.validate_config(
            data_source=report.data_source,
            selected_metrics=report.selected_metrics,
            filters=report.filters,
            group_by=report.group_by,
            sort_by=report.sort_by,
            sort_direction=report.sort_direction,
        )
        window = resolve_date_window(
            report.business,
            preset=report.date_preset,
            date_from=report.date_from,
            date_to=report.date_to,
        )
        src = validated['data_source']
        f = validated['filters']
        rows: list[dict[str, Any]] = []
        summary: dict[str, Any] = {}

        if src == CustomReport.DataSource.OVERVIEW:
            raw = BusinessIntelligenceService.get_overview_metrics(report.business, window, use_cache=False)
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.INBOX:
            raw = BusinessIntelligenceService.get_inbox_analytics(
                report.business, window, channel=f.get('channel', ''), status=f.get('status', ''), use_cache=False
            )
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.AI:
            raw = BusinessIntelligenceService.get_ai_analytics(report.business, window, use_cache=False)
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.CAMPAIGNS:
            raw = BusinessIntelligenceService.get_campaign_analytics(report.business, window, use_cache=False)
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.CRM_SALES:
            raw = BusinessIntelligenceService.get_crm_analytics(report.business, window, use_cache=False)
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.AUTOMATION:
            raw = BusinessIntelligenceService.get_automation_analytics(report.business, window, use_cache=False)
            summary = {m: raw.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.CONTENT_STUDIO:
            raw = BusinessIntelligenceService.get_social_media_analytics(
                report.business, window, platform=f.get('platform', ''), use_cache=False
            )
            combined = {**raw.get('local_metrics', {}), **raw.get('provider_metrics', {})}
            summary = {m: combined.get(m) for m in validated['selected_metrics']}
            rows = [{'metric': k, 'value': v} for k, v in summary.items()]
        elif src == CustomReport.DataSource.TEAM:
            team_rows = BusinessIntelligenceService.get_team_performance(
                report.business, window, viewing_user=actor, can_view_all=True, use_cache=False
            )
            for tr in team_rows:
                row = {'name': tr['name'], 'role': tr['role']}
                for m in validated['selected_metrics']:
                    row[m] = tr.get(m)
                rows.append(row)

        if validated['sort_by'] and rows and validated['sort_by'] in rows[0]:
            reverse = validated['sort_direction'] == 'desc'
            rows.sort(key=lambda r: (r.get(validated['sort_by']) is None, r.get(validated['sort_by']) or 0), reverse=reverse)

        report.last_generated_at = timezone.now()
        report.save(update_fields=['last_generated_at', 'updated_at'])

        AnalyticsAuditLog.objects.create(
            business=report.business,
            actor=actor,
            action=AnalyticsAuditLog.Action.REPORT_RUN,
            details={'report_id': report.id, 'name': report.name, 'data_source': src},
        )
        return {
            'report': report,
            'window': window,
            'summary': summary,
            'rows': rows,
        }
