from django.contrib import admin
from apps.analytics.models import (
    AnalyticsAuditLog,
    AnalyticsDailySnapshot,
    AnalyticsExportJob,
    CustomReport,
)


@admin.register(AnalyticsDailySnapshot)
class AnalyticsDailySnapshotAdmin(admin.ModelAdmin):
    list_display = ('business', 'snapshot_date', 'computed_at')
    list_filter = ('snapshot_date',)


@admin.register(CustomReport)
class CustomReportAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'data_source', 'visibility', 'created_by', 'last_generated_at')
    list_filter = ('data_source', 'visibility')
    search_fields = ('name', 'business__name')


@admin.register(AnalyticsExportJob)
class AnalyticsExportJobAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'module', 'export_format', 'status', 'row_count', 'created_at', 'expires_at')
    list_filter = ('export_format', 'status', 'module')


@admin.register(AnalyticsAuditLog)
class AnalyticsAuditLogAdmin(admin.ModelAdmin):
    list_display = ('business', 'action', 'actor', 'timestamp')
    list_filter = ('action',)
