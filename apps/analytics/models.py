"""
Advanced Analytics & Business Intelligence Models for SocialReach AI.
Provides tenant-isolated daily snapshots, controlled custom report definitions,
background-capable export jobs with time-limited download tokens, and audit logs.
"""
from __future__ import annotations

import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AnalyticsDailySnapshot(models.Model):
    """Cached daily KPI snapshot per business for fast historical trend rendering."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='analytics_daily_snapshots',
        db_index=True,
    )
    snapshot_date = models.DateField(_('snapshot date'), db_index=True)
    metrics_data = models.JSONField(_('metrics payload'), default=dict, blank=True)
    computed_at = models.DateTimeField(_('computed at'), default=timezone.now)

    class Meta:
        ordering = ['-snapshot_date']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'snapshot_date'],
                name='unique_analytics_daily_snapshot_per_business',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'snapshot_date']),
        ]
        verbose_name = _('analytics daily snapshot')
        verbose_name_plural = _('analytics daily snapshots')

    def __str__(self) -> str:
        return f"Snapshot({self.business_id}, {self.snapshot_date})"


class CustomReport(models.Model):
    """Saved, allowlist-validated custom report configuration (no arbitrary SQL)."""

    class DataSource(models.TextChoices):
        OVERVIEW = 'OVERVIEW', _('Overview')
        INBOX = 'INBOX', _('Unified Inbox')
        AI = 'AI', _('AI Intelligence')
        CAMPAIGNS = 'CAMPAIGNS', _('Campaigns')
        CRM_SALES = 'CRM_SALES', _('CRM & Sales')
        AUTOMATION = 'AUTOMATION', _('Automation Workflows')
        CONTENT_STUDIO = 'CONTENT_STUDIO', _('Social Media / Content Studio')
        TEAM = 'TEAM', _('Team Performance')

    class Visibility(models.TextChoices):
        PRIVATE = 'PRIVATE', _('Private (Creator Only)')
        TEAM = 'TEAM', _('Shared with Business Team')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='custom_analytics_reports',
        db_index=True,
    )
    name = models.CharField(_('report name'), max_length=200)
    description = models.TextField(_('description'), blank=True)
    data_source = models.CharField(
        _('data source'),
        max_length=30,
        choices=DataSource.choices,
        default=DataSource.CRM_SALES,
        db_index=True,
    )
    selected_metrics = models.JSONField(_('selected metrics'), default=list, blank=True)
    filters = models.JSONField(_('filters'), default=dict, blank=True)
    date_preset = models.CharField(_('date preset'), max_length=30, default='last_30_days')
    date_from = models.DateField(_('date from'), null=True, blank=True)
    date_to = models.DateField(_('date to'), null=True, blank=True)
    group_by = models.CharField(_('group by'), max_length=50, blank=True)
    sort_by = models.CharField(_('sort by'), max_length=50, blank=True)
    sort_direction = models.CharField(
        _('sort direction'),
        max_length=4,
        choices=[('asc', 'Ascending'), ('desc', 'Descending')],
        default='desc',
    )
    visibility = models.CharField(
        _('visibility'),
        max_length=20,
        choices=Visibility.choices,
        default=Visibility.TEAM,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_custom_reports',
    )
    last_generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['business', 'data_source']),
            models.Index(fields=['business', 'visibility']),
        ]
        verbose_name = _('custom report')
        verbose_name_plural = _('custom reports')

    def __str__(self) -> str:
        return f"{self.name} ({self.get_data_source_display()})"


class AnalyticsExportJob(models.Model):
    """Tenant-isolated export job with time-limited download token."""

    class ExportFormat(models.TextChoices):
        CSV = 'CSV', _('CSV')
        XLSX = 'XLSX', _('Excel (XLSX)')
        PDF = 'PDF', _('PDF')

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        PROCESSING = 'PROCESSING', _('Processing')
        COMPLETED = 'COMPLETED', _('Completed')
        FAILED = 'FAILED', _('Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='analytics_export_jobs',
        db_index=True,
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='requested_analytics_exports',
    )
    report = models.ForeignKey(
        CustomReport,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='export_jobs',
    )
    module = models.CharField(_('module'), max_length=50, default='overview')
    export_format = models.CharField(
        _('format'),
        max_length=10,
        choices=ExportFormat.choices,
        default=ExportFormat.CSV,
    )
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    filters_snapshot = models.JSONField(_('filters snapshot'), default=dict, blank=True)
    row_count = models.PositiveIntegerField(_('row count'), default=0)
    file_path = models.CharField(_('relative file path'), max_length=500, blank=True)
    download_token = models.CharField(
        _('download token'),
        max_length=128,
        unique=True,
        default=uuid.uuid4,
        db_index=True,
    )
    expires_at = models.DateTimeField(_('download expires at'), null=True, blank=True)
    error_message = models.TextField(_('error message'), blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status', 'created_at']),
        ]
        verbose_name = _('analytics export job')
        verbose_name_plural = _('analytics export jobs')

    def save(self, *args, **kwargs):
        if not self.download_token:
            self.download_token = uuid.uuid4().hex
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and timezone.now() > self.expires_at)

    def __str__(self) -> str:
        return f"Export #{self.pk} [{self.export_format}] ({self.status})"


class AnalyticsAuditLog(models.Model):
    """Immutable audit log for custom report runs and data exports."""

    class Action(models.TextChoices):
        REPORT_CREATED = 'REPORT_CREATED', _('Custom Report Created')
        REPORT_UPDATED = 'REPORT_UPDATED', _('Custom Report Updated')
        REPORT_DELETED = 'REPORT_DELETED', _('Custom Report Deleted')
        REPORT_RUN = 'REPORT_RUN', _('Custom Report Executed')
        EXPORT_REQUESTED = 'EXPORT_REQUESTED', _('Export Requested')
        EXPORT_DOWNLOADED = 'EXPORT_DOWNLOADED', _('Export Downloaded')
        EXPORT_FAILED = 'EXPORT_FAILED', _('Export Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='analytics_audit_logs',
        db_index=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='analytics_audit_logs',
    )
    action = models.CharField(max_length=30, choices=Action.choices, db_index=True)
    details = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['business', 'action', 'timestamp']),
        ]
        verbose_name = _('analytics audit log')
        verbose_name_plural = _('analytics audit logs')
