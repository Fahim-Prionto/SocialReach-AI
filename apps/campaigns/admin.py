"""
Comprehensive Django Admin for the Campaigns application.
Covers Campaign, CampaignRecipient, CampaignTemplate, AudienceSegment,
CampaignSettings, CampaignEvent, CampaignSuppressionRecord, CampaignAttachment.
"""
from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils import timezone

from .models import (
    Campaign,
    CampaignRecipient,
    CampaignTemplate,
    AudienceSegment,
    CampaignSettings,
    CampaignEvent,
    CampaignSuppressionRecord,
    CampaignSuppressionAuditLog,
    CampaignDispatchAttempt,
    CampaignConversionRecord,
    CampaignAttachment,
)


# ---------------------------------------------------------------------------
# Inlines
# ---------------------------------------------------------------------------

class CampaignEventInline(admin.TabularInline):
    """Read-only inline for campaign lifecycle events."""
    model = CampaignEvent
    extra = 0
    can_delete = False
    max_num = 20
    readonly_fields = ['event_type', 'details', 'timestamp']
    fields = ['event_type', 'details', 'timestamp']
    ordering = ['-timestamp']
    verbose_name = 'Campaign Event'
    verbose_name_plural = 'Campaign Events'

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class CampaignRecipientInline(admin.TabularInline):
    """Read-only inline showing up to 10 recipients for a campaign."""
    model = CampaignRecipient
    extra = 0
    can_delete = False
    max_num = 10
    readonly_fields = [
        'destination', 'channel_type', 'status', 'exclusion_reason',
        'sent_at', 'delivered_at', 'read_at', 'attempt_count', 'provider_message_id',
    ]
    fields = [
        'destination', 'channel_type', 'status', 'exclusion_reason',
        'sent_at', 'delivered_at', 'attempt_count',
    ]
    verbose_name = 'Recipient (preview – max 10)'
    verbose_name_plural = 'Recipients (preview – max 10)'

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class CampaignAttachmentInline(admin.TabularInline):
    """Read-only inline for campaign file attachments."""
    model = CampaignAttachment
    extra = 0
    can_delete = True
    readonly_fields = ['filename', 'file_size', 'content_type', 'uploaded_at']
    fields = ['file', 'filename', 'file_size', 'content_type', 'uploaded_at']
    verbose_name = 'Attachment'
    verbose_name_plural = 'Attachments'

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# ---------------------------------------------------------------------------
# Campaign Admin
# ---------------------------------------------------------------------------

@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'business', 'status_badge', 'channel_type', 'campaign_type',
        'scheduled_at', 'sent_count', 'delivered_count', 'failed_count', 'created_at',
    ]
    list_filter = ['status', 'channel_type', 'campaign_type', 'objective', 'created_at']
    search_fields = ['name', 'business__name', 'message_body', 'whatsapp_template_name']
    readonly_fields = [
        'created_at', 'updated_at', 'started_at', 'completed_at',
        'sent_count', 'delivered_count', 'read_count', 'failed_count',
        'replied_count', 'opted_out_count', 'conversion_count', 'total_revenue',
        'total_recipients', 'eligible_recipients', 'excluded_recipients',
    ]
    list_select_related = ['business']
    date_hierarchy = 'created_at'
    inlines = [CampaignEventInline, CampaignRecipientInline, CampaignAttachmentInline]
    fieldsets = [
        ('Basic Info', {
            'fields': [
                'business', 'name', 'description', 'campaign_type',
                'channel_type', 'channel_connection', 'status', 'objective',
            ],
        }),
        ('Content', {
            'fields': [
                'subject_line', 'message_body', 'template',
                'media_url', 'media_file', 'cta_title', 'cta_url',
                'whatsapp_template_name', 'whatsapp_template_params',
            ],
            'classes': [],
        }),
        ('Audience', {
            'fields': ['audience_segment', 'audience_criteria'],
        }),
        ('Scheduling', {
            'fields': [
                'scheduled_at', 'sending_window_start', 'sending_window_end', 'timezone',
                'started_at', 'completed_at',
            ],
        }),
        ('Approval', {
            'fields': ['created_by', 'approved_by', 'approved_at', 'rejection_reason'],
        }),
        ('Audience Counts', {
            'fields': ['total_recipients', 'eligible_recipients', 'excluded_recipients'],
            'classes': ['collapse'],
        }),
        ('Delivery Metrics', {
            'fields': [
                'sent_count', 'delivered_count', 'read_count', 'failed_count',
                'replied_count', 'opted_out_count', 'conversion_count', 'total_revenue',
            ],
            'classes': ['collapse'],
        }),
        ('Timestamps', {
            'fields': ['created_at', 'updated_at'],
            'classes': ['collapse'],
        }),
    ]

    def status_badge(self, obj):
        colour_map = {
            'DRAFT': '#6c757d',
            'PENDING_APPROVAL': '#ffc107',
            'APPROVED': '#0d6efd',
            'SCHEDULED': '#0dcaf0',
            'SENDING': '#0d6efd',
            'PAUSED': '#fd7e14',
            'COMPLETED': '#198754',
            'CANCELLED': '#dc3545',
            'FAILED': '#dc3545',
        }
        colour = colour_map.get(obj.status, '#6c757d')
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:4px;font-size:0.8em;">{}</span>',
            colour,
            obj.get_status_display(),
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('business', 'template', 'audience_segment')


# ---------------------------------------------------------------------------
# CampaignRecipient Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignRecipient)
class CampaignRecipientAdmin(admin.ModelAdmin):
    list_display = [
        'campaign', 'destination', 'channel_type', 'status',
        'sent_at', 'delivered_at', 'attempt_count', 'exclusion_reason',
    ]
    list_filter = ['status', 'channel_type', 'exclusion_reason', 'created_at']
    search_fields = ['destination', 'campaign__name', 'provider_message_id', 'idempotency_key']
    readonly_fields = [
        'created_at', 'updated_at', 'sent_at', 'delivered_at', 'read_at',
        'failed_at', 'replied_at', 'converted_at',
        'idempotency_key', 'provider_message_id',
        'rendered_content',
    ]
    list_select_related = ['campaign', 'campaign__business', 'customer', 'lead', 'contact']
    date_hierarchy = 'created_at'
    fieldsets = [
        ('Identity', {
            'fields': ['business', 'campaign', 'customer', 'lead', 'contact'],
        }),
        ('Delivery', {
            'fields': ['channel_type', 'destination', 'status', 'exclusion_reason', 'rendered_content'],
        }),
        ('Provider', {
            'fields': ['idempotency_key', 'provider_message_id', 'message'],
        }),
        ('Retries', {
            'fields': ['attempt_count', 'max_retries', 'next_retry_at', 'error_code', 'error_message'],
        }),
        ('Timestamps', {
            'fields': ['sent_at', 'delivered_at', 'read_at', 'failed_at', 'created_at', 'updated_at'],
            'classes': ['collapse'],
        }),
        ('Engagement', {
            'fields': ['has_replied', 'replied_at', 'has_converted', 'converted_at', 'conversion_value'],
            'classes': ['collapse'],
        }),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'campaign', 'campaign__business', 'customer', 'lead', 'contact',
        )


# ---------------------------------------------------------------------------
# CampaignTemplate Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignTemplate)
class CampaignTemplateAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'business', 'channel_type', 'category',
        'is_whatsapp_official', 'whatsapp_template_name', 'created_at',
    ]
    list_filter = ['channel_type', 'category', 'is_whatsapp_official', 'created_at']
    search_fields = ['name', 'business__name', 'content', 'whatsapp_template_name']
    readonly_fields = ['created_at', 'updated_at']
    list_select_related = ['business']
    date_hierarchy = 'created_at'
    fieldsets = [
        ('Basic Info', {
            'fields': ['business', 'name', 'description', 'category', 'channel_type', 'created_by'],
        }),
        ('Content', {
            'fields': ['content', 'variables', 'media_url', 'cta_button_text', 'cta_button_url'],
        }),
        ('WhatsApp Official Template', {
            'fields': ['is_whatsapp_official', 'whatsapp_template_name', 'whatsapp_language'],
            'classes': ['collapse'],
            'description': 'Only required for Meta-approved WhatsApp Business Account templates.',
        }),
        ('Timestamps', {
            'fields': ['created_at', 'updated_at'],
            'classes': ['collapse'],
        }),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('business', 'created_by')


# ---------------------------------------------------------------------------
# AudienceSegment Admin
# ---------------------------------------------------------------------------

@admin.register(AudienceSegment)
class AudienceSegmentAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'business', 'segment_type', 'cached_count', 'campaign_count', 'created_at',
    ]
    list_filter = ['segment_type', 'created_at']
    search_fields = ['name', 'business__name', 'description']
    readonly_fields = ['created_at', 'updated_at', 'cached_count']
    list_select_related = ['business']
    date_hierarchy = 'created_at'
    fieldsets = [
        ('Basic Info', {
            'fields': ['business', 'name', 'description', 'segment_type', 'created_by'],
        }),
        ('Filter Criteria', {
            'fields': ['filter_conditions'],
            'description': 'JSON filter conditions: categories, stages, tags, sources, date ranges, etc.',
        }),
        ('Computed Stats', {
            'fields': ['cached_count'],
        }),
        ('Timestamps', {
            'fields': ['created_at', 'updated_at'],
            'classes': ['collapse'],
        }),
    ]

    def campaign_count(self, obj):
        count = obj.campaigns.count()
        if count:
            url = (
                reverse('admin:campaigns_campaign_changelist')
                + f'?audience_segment__id__exact={obj.pk}'
            )
            return format_html('<a href="{}">{} campaign{}</a>', url, count, 's' if count != 1 else '')
        return '—'
    campaign_count.short_description = 'Campaigns'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('business', 'created_by').prefetch_related('campaigns')


# ---------------------------------------------------------------------------
# CampaignSettings Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignSettings)
class CampaignSettingsAdmin(admin.ModelAdmin):
    list_display = [
        'business', 'monthly_message_quota', 'messages_sent_this_month',
        'quota_usage_pct', 'rate_limit_per_minute', 'require_approval',
        'max_audience_size', 'max_active_campaigns',
    ]
    list_filter = ['require_approval']
    search_fields = ['business__name']
    readonly_fields = ['messages_sent_this_month', 'created_at', 'updated_at']
    list_select_related = ['business']
    fieldsets = [
        ('Business', {'fields': ['business']}),
        ('Sending Limits', {
            'fields': [
                'monthly_message_quota', 'messages_sent_this_month',
                'max_audience_size', 'max_active_campaigns', 'rate_limit_per_minute',
            ],
        }),
        ('Approval Workflow', {
            'fields': ['require_approval'],
        }),
        ('Opt-Out Keywords', {
            'fields': ['opt_out_keywords'],
            'description': 'JSON list of keywords that trigger automatic suppression.',
        }),
        ('Timestamps', {
            'fields': ['created_at', 'updated_at'],
            'classes': ['collapse'],
        }),
    ]

    def quota_usage_pct(self, obj):
        if not obj.monthly_message_quota:
            return '—'
        pct = round((obj.messages_sent_this_month / obj.monthly_message_quota) * 100, 1)
        colour = '#dc3545' if pct > 85 else ('#ffc107' if pct > 65 else '#198754')
        return format_html(
            '<span style="color:{};">{}</span>',
            colour,
            f'{pct}%',
        )
    quota_usage_pct.short_description = 'Usage %'


# ---------------------------------------------------------------------------
# CampaignEvent Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignEvent)
class CampaignEventAdmin(admin.ModelAdmin):
    list_display = ['campaign', 'event_type', 'recipient', 'short_details', 'timestamp']
    list_filter = ['event_type', 'timestamp']
    search_fields = ['campaign__name', 'campaign__business__name']
    readonly_fields = ['business', 'campaign', 'event_type', 'recipient', 'details', 'timestamp']
    list_select_related = ['campaign', 'campaign__business', 'recipient']
    date_hierarchy = 'timestamp'
    ordering = ['-timestamp']

    def short_details(self, obj):
        if not obj.details:
            return '—'
        text = str(obj.details)
        return text[:80] + '…' if len(text) > 80 else text
    short_details.short_description = 'Details'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'business', 'campaign', 'campaign__business', 'recipient',
        )


# ---------------------------------------------------------------------------
# CampaignSuppressionRecord Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignSuppressionRecord)
class CampaignSuppressionRecordAdmin(admin.ModelAdmin):
    list_display = [
        'business', 'destination', 'channel_type', 'reason',
        'is_active', 'opt_out_text_short', 'suppressed_at',
    ]
    list_filter = ['channel_type', 'reason', 'is_active', 'suppressed_at']
    search_fields = ['destination', 'business__name', 'opt_out_text']
    readonly_fields = ['suppressed_at']
    list_select_related = ['business', 'customer', 'contact']
    date_hierarchy = 'suppressed_at'
    ordering = ['-suppressed_at']
    fieldsets = [
        ('Identity', {
            'fields': ['business', 'destination', 'channel_type'],
        }),
        ('Suppression Details', {
            'fields': ['reason', 'opt_out_text', 'is_active'],
        }),
        ('Linked Records', {
            'fields': ['customer', 'contact'],
            'classes': ['collapse'],
        }),
        ('Timestamps', {
            'fields': ['suppressed_at'],
            'classes': ['collapse'],
        }),
    ]

    def opt_out_text_short(self, obj):
        if not obj.opt_out_text:
            return '—'
        return obj.opt_out_text[:60] + '…' if len(obj.opt_out_text) > 60 else obj.opt_out_text
    opt_out_text_short.short_description = 'Opt-Out Text'

    @admin.action(description='Deactivate selected suppression records')
    def deactivate_records(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} record(s) deactivated.')

    @admin.action(description='Re-activate selected suppression records')
    def reactivate_records(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} record(s) re-activated.')

    actions = ['deactivate_records', 'reactivate_records']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('business', 'customer', 'contact')


# ---------------------------------------------------------------------------
# CampaignAttachment Admin
# ---------------------------------------------------------------------------

@admin.register(CampaignAttachment)
class CampaignAttachmentAdmin(admin.ModelAdmin):
    list_display = ['filename', 'campaign', 'business', 'content_type', 'file_size_human', 'uploaded_at']
    list_filter = ['content_type', 'uploaded_at']
    search_fields = ['filename', 'campaign__name', 'business__name']
    readonly_fields = ['uploaded_at', 'file_size']
    list_select_related = ['campaign', 'business']
    ordering = ['-uploaded_at']

    def file_size_human(self, obj):
        size = obj.file_size
        if size < 1024:
            return f'{size} B'
        elif size < 1024 ** 2:
            return f'{size / 1024:.1f} KB'
        else:
            return f'{size / 1024 ** 2:.1f} MB'
    file_size_human.short_description = 'File Size'
    file_size_human.admin_order_field = 'file_size'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('business', 'campaign')


@admin.register(CampaignDispatchAttempt)
class CampaignDispatchAttemptAdmin(admin.ModelAdmin):
    list_display = ['attempt_identifier', 'campaign', 'recipient', 'attempt_number', 'outcome', 'retry_decision', 'request_timestamp']
    list_filter = ['outcome', 'retry_decision', 'channel_type', 'created_at']
    search_fields = ['attempt_identifier', 'provider_message_id', 'campaign__name', 'recipient__destination']
    readonly_fields = [f.name for f in CampaignDispatchAttempt._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CampaignSuppressionAuditLog)
class CampaignSuppressionAuditLogAdmin(admin.ModelAdmin):
    list_display = ['suppression_record', 'action', 'actor', 'business', 'timestamp']
    list_filter = ['action', 'timestamp']
    search_fields = ['suppression_record__destination', 'reason', 'business__name']
    readonly_fields = [f.name for f in CampaignSuppressionAuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CampaignConversionRecord)
class CampaignConversionRecordAdmin(admin.ModelAdmin):
    list_display = ['campaign', 'recipient', 'conversion_type', 'revenue_amount', 'attributed_at']
    list_filter = ['conversion_type', 'attributed_at']
    search_fields = ['campaign__name', 'recipient__destination']
    readonly_fields = [f.name for f in CampaignConversionRecord._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
