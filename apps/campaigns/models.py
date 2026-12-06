"""
Campaign Management Models for SocialReach AI.
Provides multi-tenant data structures for omnichannel marketing campaigns,
audience segments, recipient delivery queues, compliance suppression,
templates, event tracking, and tenant campaign settings.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)


class CampaignSettings(models.Model):
    """Per-business campaign quota, rate limiting, and compliance settings."""

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_settings',
        verbose_name=_('business'),
    )
    monthly_message_quota = models.PositiveIntegerField(
        _('monthly message quota'),
        default=5000,
        help_text=_('Maximum outbound campaign messages permitted per billing month.'),
    )
    messages_sent_this_month = models.PositiveIntegerField(
        _('messages sent this month'),
        default=0,
    )
    max_audience_size = models.PositiveIntegerField(
        _('max audience size'),
        default=1000,
        help_text=_('Maximum recipients permitted in a single campaign broadcast.'),
    )
    max_active_campaigns = models.PositiveIntegerField(
        _('max active campaigns'),
        default=10,
    )
    require_approval = models.BooleanField(
        _('require approval'),
        default=False,
        help_text=_('If enabled, campaigns created by non-admins require Business Admin approval.'),
    )
    rate_limit_per_minute = models.PositiveIntegerField(
        _('rate limit per minute'),
        default=60,
        help_text=_('Maximum messages dispatched per minute across channels to prevent provider throttling.'),
    )
    opt_out_keywords = models.JSONField(
        _('opt-out keywords'),
        default=list,
        blank=True,
        help_text=_('Keywords that trigger automatic recipient suppression (e.g., STOP, UNSUBSCRIBE).'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('campaign settings')
        verbose_name_plural = _('campaign settings')

    def __str__(self) -> str:
        return f"CampaignSettings({self.business.name})"

    def save(self, *args, **kwargs):
        if not self.opt_out_keywords:
            self.opt_out_keywords = ['STOP', 'UNSUBSCRIBE', 'OPT OUT', 'OPTOUT', 'CANCEL', 'QUIT', 'OFF']
        super().save(*args, **kwargs)

    @property
    def remaining_quota(self) -> int:
        return max(0, self.monthly_message_quota - self.messages_sent_this_month)


class AudienceSegment(models.Model):
    """Reusable audience filter definition for targeting customers and leads."""

    class SegmentType(models.TextChoices):
        CUSTOM = 'CUSTOM', _('Custom Filtered')
        ALL_CUSTOMERS = 'ALL_CUSTOMERS', _('All Active Customers')
        ALL_LEADS = 'ALL_LEADS', _('All Active Leads')
        DYNAMIC = 'DYNAMIC', _('Dynamic Auto-Updating')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='audience_segments',
        verbose_name=_('business'),
        db_index=True,
    )
    name = models.CharField(_('segment name'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    segment_type = models.CharField(
        _('segment type'),
        max_length=20,
        choices=SegmentType.choices,
        default=SegmentType.CUSTOM,
    )
    filter_conditions = models.JSONField(
        _('filter conditions'),
        default=dict,
        blank=True,
        help_text=_('Key-value JSON criteria: categories, stages, tags, sources, date_ranges, min_sales.'),
    )
    cached_count = models.PositiveIntegerField(_('cached recipient count'), default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_audience_segments',
        verbose_name=_('created by'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'segment_type']),
        ]
        verbose_name = _('audience segment')
        verbose_name_plural = _('audience segments')

    def __str__(self) -> str:
        return f"{self.name} ({self.business.name})"


class CampaignTemplate(models.Model):
    """Pre-designed message templates for rapid campaign authoring."""

    class Category(models.TextChoices):
        WELCOME = 'WELCOME', _('Welcome & Onboarding')
        PROMOTIONAL = 'PROMOTIONAL', _('Promotional & Discounts')
        PRODUCT_LAUNCH = 'PRODUCT_LAUNCH', _('Product Launch')
        FOLLOWUP = 'FOLLOWUP', _('Customer Follow-up')
        RETENTION = 'RETENTION', _('Customer Retention')
        EVENT = 'EVENT', _('Event & Webinar Announcement')
        FEEDBACK = 'FEEDBACK', _('Feedback & Review Request')
        ANNOUNCEMENT = 'ANNOUNCEMENT', _('Company Announcement')
        CUSTOM = 'CUSTOM', _('Custom Message')

    class ChannelType(models.TextChoices):
        ALL = 'ALL', _('All Channels (Omnichannel)')
        WHATSAPP = 'WHATSAPP', _('WhatsApp')
        FACEBOOK = 'FACEBOOK', _('Facebook Messenger')
        INSTAGRAM = 'INSTAGRAM', _('Instagram DM')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_templates',
        verbose_name=_('business'),
        db_index=True,
    )
    name = models.CharField(_('template name'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    category = models.CharField(
        _('category'),
        max_length=30,
        choices=Category.choices,
        default=Category.PROMOTIONAL,
    )
    channel_type = models.CharField(
        _('channel type'),
        max_length=20,
        choices=ChannelType.choices,
        default=ChannelType.ALL,
    )
    content = models.TextField(
        _('message template content'),
        help_text=_('Body text with dynamic placeholders like {{first_name}}, {{business_name}}.'),
    )
    variables = models.JSONField(
        _('supported variables'),
        default=list,
        blank=True,
    )
    media_url = models.URLField(_('media URL'), blank=True)
    cta_button_text = models.CharField(_('CTA button text'), max_length=100, blank=True)
    cta_button_url = models.URLField(_('CTA button URL'), blank=True)

    # Official WhatsApp template mapping
    is_whatsapp_official = models.BooleanField(
        _('is WhatsApp official template'),
        default=False,
        help_text=_('Flag indicating this maps to a Meta-approved WhatsApp Business template.'),
    )
    whatsapp_template_name = models.CharField(_('WhatsApp template name'), max_length=255, blank=True)
    whatsapp_language = models.CharField(_('WhatsApp language'), max_length=20, default='en')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_campaign_templates',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'channel_type']),
            models.Index(fields=['business', 'category']),
        ]
        verbose_name = _('campaign template')
        verbose_name_plural = _('campaign templates')

    def __str__(self) -> str:
        return f"{self.name} [{self.get_channel_type_display()}]"


class Campaign(models.Model):
    """Marketing and engagement campaign for omnichannel delivery."""

    class Objective(models.TextChoices):
        INCREASE_SALES = 'INCREASE_SALES', _('Increase Sales')
        GENERATE_LEADS = 'GENERATE_LEADS', _('Generate Leads')
        PROMOTE_PRODUCTS = 'PROMOTE_PRODUCTS', _('Promote Products')
        RETAIN_CUSTOMERS = 'RETAIN_CUSTOMERS', _('Retain Customers')
        ENGAGEMENT = 'ENGAGEMENT', _('Customer Engagement')
        ANNOUNCE_EVENTS = 'ANNOUNCE_EVENTS', _('Announce Events')
        COLLECT_FEEDBACK = 'COLLECT_FEEDBACK', _('Collect Feedback')
        OTHER = 'OTHER', _('Other')

    class CampaignType(models.TextChoices):
        MARKETING = 'MARKETING', _('Marketing')
        PROMOTIONAL = 'PROMOTIONAL', _('Promotional')
        RETENTION = 'RETENTION', _('Customer Retention')
        PRODUCT_ANNOUNCEMENT = 'PRODUCT_ANNOUNCEMENT', _('Product Announcement')
        EVENT = 'EVENT', _('Event Announcement')
        SUPPORT_FOLLOWUP = 'SUPPORT_FOLLOWUP', _('Support Follow-up')
        LEAD_NURTURING = 'LEAD_NURTURING', _('Lead Nurturing')
        CUSTOM = 'CUSTOM', _('Custom Broadcast')

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        PENDING_APPROVAL = 'PENDING_APPROVAL', _('Pending Approval')
        APPROVED = 'APPROVED', _('Approved')
        SCHEDULED = 'SCHEDULED', _('Scheduled')
        SENDING = 'SENDING', _('Sending')
        PAUSED = 'PAUSED', _('Paused')
        COMPLETED = 'COMPLETED', _('Completed')
        CANCELLED = 'CANCELLED', _('Cancelled')
        FAILED = 'FAILED', _('Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaigns',
        verbose_name=_('business'),
        db_index=True,
    )
    name = models.CharField(_('campaign name'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    objective = models.CharField(
        _('objective'),
        max_length=30,
        choices=Objective.choices,
        default=Objective.INCREASE_SALES,
    )
    campaign_type = models.CharField(
        _('campaign type'),
        max_length=30,
        choices=CampaignType.choices,
        default=CampaignType.MARKETING,
    )
    status = models.CharField(
        _('status'),
        max_length=30,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    # Channel configuration
    channel_connection = models.ForeignKey(
        'integrations.ChannelConnection',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaigns',
        verbose_name=_('channel connection'),
    )
    channel_type = models.CharField(
        _('channel type'),
        max_length=20,
        choices=CampaignTemplate.ChannelType.choices,
        default=CampaignTemplate.ChannelType.WHATSAPP,
    )

    # Audience & Segmentation
    audience_segment = models.ForeignKey(
        AudienceSegment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaigns',
        verbose_name=_('audience segment'),
    )
    audience_criteria = models.JSONField(
        _('audience criteria snapshot'),
        default=dict,
        blank=True,
    )

    # Content & Template
    template = models.ForeignKey(
        CampaignTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaigns',
        verbose_name=_('template'),
    )
    message_body = models.TextField(_('message body'))
    media_url = models.URLField(_('media URL'), blank=True)
    media_file = models.FileField(_('media file attachment'), upload_to='campaigns/media/', null=True, blank=True)
    cta_title = models.CharField(_('CTA title'), max_length=100, blank=True)
    cta_url = models.URLField(_('CTA URL'), blank=True)

    # Official WhatsApp Template parameters
    whatsapp_template_name = models.CharField(_('WhatsApp template name'), max_length=255, blank=True)
    whatsapp_template_language = models.CharField(_('WhatsApp template language'), max_length=20, default='en', blank=True)
    whatsapp_template_params = models.JSONField(_('WhatsApp template params'), default=list, blank=True)

    # Scheduling
    scheduled_at = models.DateTimeField(_('scheduled sending date'), null=True, blank=True, db_index=True)
    timezone = models.CharField(_('timezone'), max_length=50, default='UTC')
    sending_window_start = models.TimeField(_('sending window start'), null=True, blank=True)
    sending_window_end = models.TimeField(_('sending window end'), null=True, blank=True)
    started_at = models.DateTimeField(_('started at'), null=True, blank=True)
    paused_at = models.DateTimeField(_('paused at'), null=True, blank=True)
    completed_at = models.DateTimeField(_('completed at'), null=True, blank=True)

    # Audience counts
    total_recipients = models.PositiveIntegerField(_('total contacts targeted'), default=0)
    eligible_recipients = models.PositiveIntegerField(_('eligible recipients'), default=0)
    excluded_recipients = models.PositiveIntegerField(_('excluded recipients'), default=0)

    # Delivery performance metrics
    sent_count = models.PositiveIntegerField(_('messages accepted by provider'), default=0)
    delivered_count = models.PositiveIntegerField(_('messages confirmed delivered'), default=0)
    read_count = models.PositiveIntegerField(_('messages read'), default=0)
    failed_count = models.PositiveIntegerField(_('messages failed'), default=0)
    skipped_count = models.PositiveIntegerField(_('messages skipped/excluded'), default=0)
    replied_count = models.PositiveIntegerField(_('replies received'), default=0)
    opted_out_count = models.PositiveIntegerField(_('opt-outs generated'), default=0)
    conversion_count = models.PositiveIntegerField(_('conversions attributed'), default=0)
    total_revenue = models.DecimalField(_('attributed revenue'), max_digits=14, decimal_places=2, default=Decimal('0.00'))

    # Approvals, Cancellation & Auditing
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_campaigns',
        verbose_name=_('created by'),
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_campaigns',
        verbose_name=_('approved by'),
    )
    approved_at = models.DateTimeField(_('approved at'), null=True, blank=True)
    rejection_reason = models.TextField(_('rejection reason'), blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cancelled_campaigns',
        verbose_name=_('cancelled by'),
    )
    cancelled_at = models.DateTimeField(_('cancelled at'), null=True, blank=True)
    cancellation_reason = models.TextField(_('cancellation reason'), blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'channel_type']),
            models.Index(fields=['scheduled_at', 'status']),
        ]
        verbose_name = _('campaign')
        verbose_name_plural = _('campaigns')

    def __str__(self) -> str:
        return f"{self.name} ({self.get_status_display()})"

    @property
    def is_editable(self) -> bool:
        return self.status in [self.Status.DRAFT, self.Status.PENDING_APPROVAL]

    @property
    def can_cancel(self) -> bool:
        return self.status in [self.Status.SCHEDULED, self.Status.SENDING, self.Status.PAUSED, self.Status.PENDING_APPROVAL]

    @property
    def can_pause(self) -> bool:
        return self.status == self.Status.SENDING

    @property
    def can_resume(self) -> bool:
        return self.status == self.Status.PAUSED

    @property
    def delivery_rate(self) -> Decimal:
        if self.sent_count <= 0:
            return Decimal('0.00')
        return ((Decimal(self.delivered_count) / Decimal(self.sent_count)) * Decimal('100.00')).quantize(Decimal('0.01'))

    @property
    def read_rate(self) -> Decimal:
        if self.delivered_count <= 0:
            return Decimal('0.00')
        return ((Decimal(self.read_count) / Decimal(self.delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01'))

    @property
    def reply_rate(self) -> Decimal:
        if self.delivered_count <= 0:
            return Decimal('0.00')
        return ((Decimal(self.replied_count) / Decimal(self.delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01'))

    @property
    def failure_rate(self) -> Decimal:
        if self.sent_count <= 0:
            return Decimal('0.00')
        return ((Decimal(self.failed_count) / Decimal(self.sent_count)) * Decimal('100.00')).quantize(Decimal('0.01'))

    @property
    def conversion_rate(self) -> Decimal:
        if self.delivered_count <= 0:
            return Decimal('0.00')
        return ((Decimal(self.conversion_count) / Decimal(self.delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01'))


class CampaignRecipient(models.Model):
    """Individual recipient delivery queue item within a campaign broadcast."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        PROCESSING = 'PROCESSING', _('Processing')
        SENT = 'SENT', _('Sent (Accepted by Provider)')
        DELIVERED = 'DELIVERED', _('Delivered')
        READ = 'READ', _('Read')
        FAILED = 'FAILED', _('Failed')
        SKIPPED = 'SKIPPED', _('Skipped / Excluded')
        CANCELLED = 'CANCELLED', _('Cancelled')

    class ExclusionReason(models.TextChoices):
        NONE = '', _('None')
        NO_CONSENT = 'NO_CONSENT', _('Missing Marketing Consent')
        OPTED_OUT = 'OPTED_OUT', _('Recipient Opted Out')
        SUPPRESSED = 'SUPPRESSED', _('Suppression List Match')
        WINDOW_EXPIRED = 'WINDOW_EXPIRED', _('24-Hour Messaging Window Closed')
        QUOTA_EXCEEDED = 'QUOTA_EXCEEDED', _('Monthly Quota Exceeded')
        INVALID_DESTINATION = 'INVALID_DESTINATION', _('Missing or Invalid Destination')
        CHANNEL_DISCONNECTED = 'CHANNEL_DISCONNECTED', _('Channel Connection Inactive')
        POLICY_BLOCKED = 'POLICY_BLOCKED', _('Channel Messaging Policy Blocked')
        TEMPLATE_REQUIRED = 'TEMPLATE_REQUIRED', _('Approved Template Required')
        CAMPAIGN_CANCELLED = 'CAMPAIGN_CANCELLED', _('Campaign Cancelled')
        CHANNEL_UNSUPPORTED = 'CHANNEL_UNSUPPORTED', _('Channel Unsupported')
        CUSTOMER_INACTIVE = 'CUSTOMER_INACTIVE', _('Customer/Business Inactive')
        RATE_LIMITED = 'RATE_LIMITED', _('Rate Limited')

    class DispatchOutcome(models.TextChoices):
        NONE = '', _('None')
        ACCEPTED = 'ACCEPTED', _('Accepted by Provider')
        REJECTED = 'REJECTED', _('Rejected by Provider')
        UNKNOWN = 'UNKNOWN', _('Unknown / Ambiguous Outcome')
        RETRYABLE_FAILURE = 'RETRYABLE_FAILURE', _('Retryable Failure')
        TERMINAL_FAILURE = 'TERMINAL_FAILURE', _('Terminal Failure')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_recipients',
        verbose_name=_('business'),
        db_index=True,
    )
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name='recipients',
        verbose_name=_('campaign'),
        db_index=True,
    )
    customer = models.ForeignKey(
        'crm.Customer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_recipients',
        verbose_name=_('customer'),
    )
    lead = models.ForeignKey(
        'crm.Lead',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_recipients',
        verbose_name=_('lead'),
    )
    contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_recipients',
        verbose_name=_('contact'),
    )

    channel_type = models.CharField(_('channel type'), max_length=20)
    destination = models.CharField(_('recipient destination address / phone / PSID'), max_length=255)
    status = models.CharField(
        _('queue delivery status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    exclusion_reason = models.CharField(
        _('exclusion reason'),
        max_length=30,
        choices=ExclusionReason.choices,
        default=ExclusionReason.NONE,
        blank=True,
    )
    rendered_content = models.TextField(_('personalized rendered text content'), blank=True)

    # Concurrency, Leases & Idempotency
    idempotency_key = models.CharField(
        _('idempotency key'),
        max_length=120,
        blank=True,
        db_index=True,
    )
    provider_message_id = models.CharField(
        _('provider message ID'),
        max_length=255,
        blank=True,
        db_index=True,
    )
    message = models.ForeignKey(
        'unified_inbox.Message',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_recipient',
        verbose_name=_('inbox message'),
    )
    dispatch_outcome = models.CharField(
        _('last dispatch outcome'),
        max_length=25,
        choices=DispatchOutcome.choices,
        default=DispatchOutcome.NONE,
        blank=True,
        db_index=True,
    )
    locked_at = models.DateTimeField(_('processing locked at'), null=True, blank=True)
    locked_by = models.CharField(_('locked by worker'), max_length=120, blank=True)
    lease_expires_at = models.DateTimeField(_('processing lease expires at'), null=True, blank=True, db_index=True)
    processing_token = models.CharField(_('processing attempt token'), max_length=64, blank=True)

    # Retries
    attempt_count = models.PositiveIntegerField(_('attempt count'), default=0)
    max_retries = models.PositiveIntegerField(_('max retries'), default=3)
    next_retry_at = models.DateTimeField(_('next retry timestamp'), null=True, blank=True)

    # Timestamps
    sent_at = models.DateTimeField(_('provider accepted at'), null=True, blank=True)
    delivered_at = models.DateTimeField(_('confirmed delivered at'), null=True, blank=True)
    read_at = models.DateTimeField(_('read at'), null=True, blank=True)
    failed_at = models.DateTimeField(_('failed at'), null=True, blank=True)
    cancelled_at = models.DateTimeField(_('cancelled at'), null=True, blank=True)
    last_status_event_at = models.DateTimeField(_('last status event timestamp'), null=True, blank=True)
    error_code = models.CharField(_('error code'), max_length=100, blank=True)
    error_message = models.TextField(_('error message'), blank=True)

    # Engagement & Conversion
    has_replied = models.BooleanField(_('has replied'), default=False)
    replied_at = models.DateTimeField(_('replied at'), null=True, blank=True)
    has_converted = models.BooleanField(_('has converted'), default=False)
    converted_at = models.DateTimeField(_('converted at'), null=True, blank=True)
    conversion_value = models.DecimalField(_('conversion value'), max_digits=12, decimal_places=2, default=Decimal('0.00'))

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['campaign', 'channel_type', 'destination'],
                name='unique_campaign_recipient_destination',
            ),
            models.UniqueConstraint(
                fields=['business', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_campaign_recipient_idempotency_key',
            ),
            models.UniqueConstraint(
                fields=['business', 'channel_type', 'provider_message_id'],
                condition=~models.Q(provider_message_id=''),
                name='unique_campaign_provider_message_id',
            ),
        ]
        indexes = [
            models.Index(fields=['campaign', 'status']),
            models.Index(fields=['business', 'status']),
            models.Index(fields=['status', 'lease_expires_at']),
            models.Index(fields=['status', 'next_retry_at']),
            models.Index(fields=['provider_message_id']),
            models.Index(fields=['idempotency_key']),
        ]
        verbose_name = _('campaign recipient')
        verbose_name_plural = _('campaign recipients')

    def __str__(self) -> str:
        return f"{self.campaign.name} -> {self.destination} ({self.get_status_display()})"


class CampaignDispatchAttempt(models.Model):
    """Immutable per-attempt dispatch log preserving provider request/response & timeout outcomes."""

    class RetryDecision(models.TextChoices):
        COMPLETED = 'COMPLETED', _('Completed (No Retry Needed)')
        RETRY = 'RETRY', _('Scheduled for Retry')
        DO_NOT_RETRY = 'DO_NOT_RETRY', _('Do Not Retry (Terminal / Policy Blocked)')
        RECONCILE_REQUIRED = 'RECONCILE_REQUIRED', _('Ambiguous Timeout — Reconciliation Required')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_dispatch_attempts',
        verbose_name=_('business'),
        db_index=True,
    )
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name='dispatch_attempts',
        verbose_name=_('campaign'),
        db_index=True,
    )
    recipient = models.ForeignKey(
        CampaignRecipient,
        on_delete=models.CASCADE,
        related_name='dispatch_attempts',
        verbose_name=_('recipient'),
        db_index=True,
    )
    channel_type = models.CharField(_('channel type'), max_length=20)
    attempt_number = models.PositiveIntegerField(_('attempt number'))
    attempt_identifier = models.CharField(_('attempt identifier'), max_length=120, unique=True)
    request_timestamp = models.DateTimeField(_('request timestamp'), default=timezone.now)
    completion_timestamp = models.DateTimeField(_('completion timestamp'), null=True, blank=True)
    outcome = models.CharField(
        _('dispatch outcome'),
        max_length=25,
        choices=CampaignRecipient.DispatchOutcome.choices,
        default=CampaignRecipient.DispatchOutcome.NONE,
        db_index=True,
    )
    provider_message_id = models.CharField(_('provider message ID'), max_length=255, blank=True, db_index=True)
    error_code = models.CharField(_('error code'), max_length=100, blank=True)
    error_details = models.TextField(_('error details'), blank=True)
    retry_decision = models.CharField(
        _('retry decision'),
        max_length=30,
        choices=RetryDecision.choices,
        default=RetryDecision.COMPLETED,
    )
    request_context = models.JSONField(_('safe request context'), default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['recipient', 'attempt_number'],
                name='unique_recipient_attempt_number',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'outcome']),
            models.Index(fields=['campaign', 'outcome']),
        ]
        verbose_name = _('campaign dispatch attempt')
        verbose_name_plural = _('campaign dispatch attempts')

    def __str__(self) -> str:
        return f"Attempt #{self.attempt_number} ({self.outcome}) -> Recipient #{self.recipient_id}"


class CampaignEvent(models.Model):
    """Audit log and lifecycle event history for a campaign."""

    class EventType(models.TextChoices):
        CREATED = 'CREATED', _('Campaign Created')
        SUBMITTED_FOR_APPROVAL = 'SUBMITTED_FOR_APPROVAL', _('Submitted for Approval')
        APPROVED = 'APPROVED', _('Campaign Approved')
        REJECTED = 'REJECTED', _('Campaign Rejected')
        SCHEDULED = 'SCHEDULED', _('Campaign Scheduled')
        STARTED = 'STARTED', _('Campaign Started')
        PAUSED = 'PAUSED', _('Campaign Paused')
        RESUMED = 'RESUMED', _('Campaign Resumed')
        CANCELLED = 'CANCELLED', _('Campaign Cancelled')
        COMPLETED = 'COMPLETED', _('Campaign Completed')
        DISPATCH_ATTEMPT = 'DISPATCH_ATTEMPT', _('Recipient Dispatch Attempt')
        SENT = 'SENT', _('Message Accepted by Provider')
        DELIVERED = 'DELIVERED', _('Message Delivered')
        READ = 'READ', _('Message Read')
        FAILED = 'FAILED', _('Message Failed')
        RETRY_SCHEDULED = 'RETRY_SCHEDULED', _('Recipient Retry Scheduled')
        UNKNOWN_OUTCOME = 'UNKNOWN_OUTCOME', _('Ambiguous Provider Outcome')
        POLICY_BLOCKED = 'POLICY_BLOCKED', _('Channel Policy Blocked')
        REPLY = 'REPLY', _('Recipient Replied')
        OPT_OUT = 'OPT_OUT', _('Recipient Opted Out')
        SUPPRESSED = 'SUPPRESSED', _('Recipient Suppressed')
        CONVERSION = 'CONVERSION', _('Conversion Attributed')
        RECONCILIATION = 'RECONCILIATION', _('Campaign Reconciliation')
        RECOVERY = 'RECOVERY', _('Queue Recovery Action')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_events',
        verbose_name=_('business'),
        db_index=True,
    )
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name='events',
        verbose_name=_('campaign'),
        db_index=True,
    )
    recipient = models.ForeignKey(
        CampaignRecipient,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='events',
        verbose_name=_('recipient'),
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_events',
        verbose_name=_('actor'),
    )
    event_type = models.CharField(
        _('event type'),
        max_length=30,
        choices=EventType.choices,
        db_index=True,
    )
    details = models.JSONField(_('event details payload'), default=dict, blank=True)
    timestamp = models.DateTimeField(_('timestamp'), default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['business', 'event_type']),
            models.Index(fields=['campaign', 'event_type']),
            models.Index(fields=['timestamp']),
        ]
        verbose_name = _('campaign event')
        verbose_name_plural = _('campaign events')

    def __str__(self) -> str:
        return f"[{self.get_event_type_display()}] Campaign #{self.campaign_id} @ {self.timestamp}"


class CampaignSuppressionRecord(models.Model):
    """Marketing suppression and opt-out registry to protect customer consent."""

    class Reason(models.TextChoices):
        OPT_OUT = 'OPT_OUT', _('Customer Opted Out (STOP/UNSUBSCRIBE)')
        BOUNCE = 'BOUNCE', _('Permanent Delivery Failure / Invalid Number')
        COMPLAINT = 'COMPLAINT', _('Spam Complaint Reported')
        MANUAL = 'MANUAL', _('Manually Suppressed by Admin')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_suppression_records',
        verbose_name=_('business'),
        db_index=True,
    )
    destination = models.CharField(
        _('destination address / phone / PSID'),
        max_length=255,
        db_index=True,
    )
    channel_type = models.CharField(
        _('channel type'),
        max_length=20,
        choices=CampaignTemplate.ChannelType.choices,
        default=CampaignTemplate.ChannelType.ALL,
    )
    customer = models.ForeignKey(
        'crm.Customer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='suppression_records',
    )
    contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='suppression_records',
    )
    reason = models.CharField(
        _('suppression reason'),
        max_length=20,
        choices=Reason.choices,
        default=Reason.OPT_OUT,
    )
    opt_out_text = models.CharField(_('incoming opt-out text message'), max_length=255, blank=True)
    is_active = models.BooleanField(_('is active suppression'), default=True, db_index=True)
    suppressed_at = models.DateTimeField(_('suppressed timestamp'), default=timezone.now)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='added_suppressions',
    )
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='revoked_suppressions',
    )
    revoked_at = models.DateTimeField(_('revoked timestamp'), null=True, blank=True)
    revocation_reason = models.TextField(_('revocation reason'), blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-suppressed_at']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'destination', 'channel_type'],
                name='unique_business_suppression_destination_channel',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'destination']),
            models.Index(fields=['business', 'is_active']),
        ]
        verbose_name = _('campaign suppression record')
        verbose_name_plural = _('campaign suppression records')

    def __str__(self) -> str:
        return f"Suppressed: {self.destination} ({self.get_reason_display()})"


class CampaignSuppressionAuditLog(models.Model):
    """Immutable audit trail for suppression additions, reactivations, and revocations."""

    class Action(models.TextChoices):
        SUPPRESSED = 'SUPPRESSED', _('Suppressed')
        REACTIVATED = 'REACTIVATED', _('Reactivated')
        REVOKED = 'REVOKED', _('Revoked by Authorized Admin')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_suppression_audit_logs',
        db_index=True,
    )
    suppression_record = models.ForeignKey(
        CampaignSuppressionRecord,
        on_delete=models.CASCADE,
        related_name='audit_logs',
    )
    action = models.CharField(_('action'), max_length=20, choices=Action.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='suppression_audit_logs',
    )
    reason = models.TextField(_('reason'), blank=True)
    details = models.JSONField(_('details'), default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name = _('campaign suppression audit log')
        verbose_name_plural = _('campaign suppression audit logs')

    def __str__(self) -> str:
        return f"[{self.action}] {self.suppression_record.destination} @ {self.timestamp}"


class CampaignConversionRecord(models.Model):
    """Auditable CRM conversion attribution linked to a campaign recipient."""

    class ConversionType(models.TextChoices):
        LEAD_CONVERTED = 'LEAD_CONVERTED', _('Lead Converted to Customer')
        SALE_CREATED = 'SALE_CREATED', _('Sale Attributed')
        MANUAL = 'MANUAL', _('Manual Attribution')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_conversions',
        db_index=True,
    )
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name='conversions',
        db_index=True,
    )
    recipient = models.ForeignKey(
        CampaignRecipient,
        on_delete=models.CASCADE,
        related_name='conversions',
    )
    customer = models.ForeignKey(
        'crm.Customer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_conversions',
    )
    lead = models.ForeignKey(
        'crm.Lead',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_conversions',
    )
    sale = models.ForeignKey(
        'crm.Sale',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='campaign_conversions',
    )
    conversion_type = models.CharField(
        _('conversion type'),
        max_length=30,
        choices=ConversionType.choices,
    )
    revenue_amount = models.DecimalField(
        _('attributed revenue'),
        max_digits=14,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    attribution_method = models.CharField(_('attribution method'), max_length=60, default='RECENT_CAMPAIGN_TOUCH')
    attributed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-attributed_at']
        constraints = [
            models.UniqueConstraint(
                fields=['campaign', 'lead'],
                condition=models.Q(lead__isnull=False),
                name='unique_campaign_lead_conversion',
            ),
            models.UniqueConstraint(
                fields=['campaign', 'sale'],
                condition=models.Q(sale__isnull=False),
                name='unique_campaign_sale_conversion',
            ),
        ]
        verbose_name = _('campaign conversion record')
        verbose_name_plural = _('campaign conversion records')

    def __str__(self) -> str:
        return f"Conversion ({self.conversion_type}) -> Campaign #{self.campaign_id}"


class CampaignAttachment(models.Model):
    """File attachments uploaded for campaign media headers or documents."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='campaign_attachments',
        verbose_name=_('business'),
    )
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name='attachments',
        verbose_name=_('campaign'),
    )
    file = models.FileField(_('attachment file'), upload_to='campaigns/attachments/')
    filename = models.CharField(_('original filename'), max_length=255)
    file_size = models.PositiveIntegerField(_('file size in bytes'), default=0)
    content_type = models.CharField(_('MIME content type'), max_length=100)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_campaign_attachments',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']
        verbose_name = _('campaign attachment')
        verbose_name_plural = _('campaign attachments')

    def __str__(self) -> str:
        return f"{self.filename} ({self.file_size} bytes)"
