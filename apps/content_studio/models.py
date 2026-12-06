"""
Content Studio & Social Media Scheduler Models for SocialReach AI.
Multi-tenant models for social posts, platform-specific targets, private media library,
reusable content templates, hashtag collections, approval history, publishing attempts,
and provider insights.
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _


def content_asset_upload_path(instance, filename: str) -> str:
    """Tenant-scoped private upload path for SocialMediaAsset files."""
    ext = os.path.splitext(filename or '')[1].lower()
    safe_name = f"{uuid.uuid4().hex}{ext}"
    biz_id = getattr(instance, 'business_id', None) or 'unassigned'
    return f"content_studio/assets/{biz_id}/{safe_name}"


class ContentStudioSettings(models.Model):
    """Per-business governance, approval, timezone, and suspension settings for Content Studio."""

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='content_studio_settings',
        verbose_name=_('business'),
    )
    require_approval = models.BooleanField(
        _('require approval before scheduling/publishing'),
        default=False,
    )
    require_separation_of_duties = models.BooleanField(
        _('prevent creator from self-approving'),
        default=True,
    )
    default_timezone = models.CharField(_('default publishing timezone'), max_length=50, default='UTC')
    is_publishing_suspended = models.BooleanField(
        _('publishing suspended by super admin'),
        default=False,
        db_index=True,
    )
    suspension_reason = models.TextField(_('suspension reason'), blank=True)
    suspended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='suspended_content_studios',
    )
    suspended_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('content studio settings')
        verbose_name_plural = _('content studio settings')

    def __str__(self) -> str:
        return f"ContentStudioSettings({self.business.name})"

    @classmethod
    def for_business(cls, business) -> 'ContentStudioSettings':
        obj, _ = cls.objects.get_or_create(business=business)
        return obj


class SocialContentCategory(models.Model):
    """Business-scoped content categories for organizing posts, media, and templates."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_content_categories',
        db_index=True,
    )
    name = models.CharField(_('category name'), max_length=100)
    slug = models.SlugField(_('slug'), max_length=110)
    color = models.CharField(_('badge color'), max_length=20, default='#4f46e5')
    description = models.TextField(_('description'), blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'slug'],
                name='unique_content_category_slug_per_business',
            ),
        ]
        verbose_name = _('social content category')
        verbose_name_plural = _('social content categories')

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or 'category'
            slug = base
            idx = 1
            while SocialContentCategory.objects.filter(business=self.business, slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{idx}"
                idx += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name} ({self.business.name})"


class SocialMediaFolder(models.Model):
    """Media Library folder / collection."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_media_folders',
        db_index=True,
    )
    name = models.CharField(_('folder name'), max_length=120)
    description = models.TextField(_('description'), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_media_folders',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'name'],
                name='unique_media_folder_per_business',
            ),
        ]
        verbose_name = _('social media folder')
        verbose_name_plural = _('social media folders')

    def __str__(self) -> str:
        return self.name


class SocialMediaAsset(models.Model):
    """Tenant-isolated media library asset (image or video)."""

    class MediaType(models.TextChoices):
        IMAGE = 'IMAGE', _('Image')
        VIDEO = 'VIDEO', _('Video')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_media_assets',
        db_index=True,
    )
    folder = models.ForeignKey(
        SocialMediaFolder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assets',
    )
    category = models.ForeignKey(
        SocialContentCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='media_assets',
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_social_media_assets',
    )
    title = models.CharField(_('title'), max_length=255, blank=True)
    original_filename = models.CharField(_('original filename'), max_length=255)
    stored_file = models.FileField(_('stored file'), upload_to=content_asset_upload_path)
    media_type = models.CharField(
        _('media type'),
        max_length=15,
        choices=MediaType.choices,
        default=MediaType.IMAGE,
        db_index=True,
    )
    mime_type = models.CharField(_('MIME type'), max_length=100)
    file_size = models.PositiveIntegerField(_('file size in bytes'), default=0)
    width = models.PositiveIntegerField(_('width px'), null=True, blank=True)
    height = models.PositiveIntegerField(_('height px'), null=True, blank=True)
    duration_seconds = models.FloatField(_('duration seconds'), null=True, blank=True)
    alt_text = models.CharField(_('alt text'), max_length=500, blank=True)
    description = models.TextField(_('description'), blank=True)
    tags = models.JSONField(_('tags'), default=list, blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'media_type', 'is_archived']),
        ]
        verbose_name = _('social media asset')
        verbose_name_plural = _('social media assets')

    def __str__(self) -> str:
        return self.title or self.original_filename


class HashtagCollection(models.Model):
    """Saved reusable collections of hashtags."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='hashtag_collections',
        db_index=True,
    )
    name = models.CharField(_('collection name'), max_length=150)
    category = models.ForeignKey(
        SocialContentCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='hashtag_collections',
    )
    hashtags = models.JSONField(_('hashtags list'), default=list)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_hashtag_collections',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = _('hashtag collection')
        verbose_name_plural = _('hashtag collections')

    def __str__(self) -> str:
        return f"{self.name} ({len(self.hashtags)} tags)"


class SocialContentTemplate(models.Model):
    """
    Reusable local Content Studio post templates.
    Separate from Meta WhatsApp / Campaign messaging templates.
    """

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_content_templates',
        db_index=True,
    )
    name = models.CharField(_('template name'), max_length=200)
    description = models.TextField(_('description'), blank=True)
    category = models.ForeignKey(
        SocialContentCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='templates',
    )
    default_caption = models.TextField(_('default caption'))
    default_hashtags = models.JSONField(_('default hashtags'), default=list, blank=True)
    media_placeholders = models.JSONField(_('media placeholders'), default=list, blank=True)
    platform_config = models.JSONField(_('platform configuration'), default=dict, blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_social_templates',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = _('social content template')
        verbose_name_plural = _('social content templates')

    def __str__(self) -> str:
        return self.name


class SocialPost(models.Model):
    """Master social media post coordinated across one or multiple connected accounts."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        PENDING_APPROVAL = 'PENDING_APPROVAL', _('Pending Approval')
        CHANGES_REQUESTED = 'CHANGES_REQUESTED', _('Changes Requested')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')
        SCHEDULED = 'SCHEDULED', _('Scheduled')
        PUBLISHING = 'PUBLISHING', _('Publishing')
        PUBLISHED = 'PUBLISHED', _('Published')
        PARTIALLY_PUBLISHED = 'PARTIALLY_PUBLISHED', _('Partially Published')
        FAILED = 'FAILED', _('Failed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    class ApprovalStatus(models.TextChoices):
        NOT_REQUIRED = 'NOT_REQUIRED', _('Not Required')
        PENDING = 'PENDING', _('Pending Review')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')
        CHANGES_REQUESTED = 'CHANGES_REQUESTED', _('Changes Requested')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_posts',
        db_index=True,
    )
    title = models.CharField(_('internal title'), max_length=255)
    internal_description = models.TextField(_('internal notes / description'), blank=True)
    category = models.ForeignKey(
        SocialContentCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='posts',
    )
    template = models.ForeignKey(
        SocialContentTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='posts',
    )
    base_caption = models.TextField(_('base caption'), blank=True)
    base_hashtags = models.JSONField(_('base hashtags'), default=list, blank=True)
    link_url = models.URLField(_('link URL'), blank=True)
    first_comment = models.TextField(_('first comment'), blank=True)

    status = models.CharField(
        _('overall status'),
        max_length=25,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    approval_status = models.CharField(
        _('approval status'),
        max_length=25,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.NOT_REQUIRED,
        db_index=True,
    )
    requires_approval = models.BooleanField(default=False)
    ai_generated = models.BooleanField(default=False)
    content_version = models.PositiveIntegerField(default=1)

    scheduled_at = models.DateTimeField(_('scheduled datetime'), null=True, blank=True, db_index=True)
    timezone = models.CharField(_('timezone'), max_length=50, default='UTC')
    published_at = models.DateTimeField(_('published timestamp'), null=True, blank=True)

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cancelled_social_posts',
    )
    cancellation_reason = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_social_posts',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_social_posts',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'scheduled_at']),
        ]
        verbose_name = _('social post')
        verbose_name_plural = _('social posts')

    def __str__(self) -> str:
        return f"{self.title} ({self.get_status_display()})"

    @property
    def is_editable(self) -> bool:
        return self.status in (
            self.Status.DRAFT,
            self.Status.CHANGES_REQUESTED,
            self.Status.REJECTED,
            self.Status.APPROVED,
            self.Status.SCHEDULED,
        )

    @property
    def can_cancel(self) -> bool:
        return self.status in (
            self.Status.PENDING_APPROVAL,
            self.Status.APPROVED,
            self.Status.SCHEDULED,
        )

    @property
    def can_reschedule(self) -> bool:
        return self.status in (
            self.Status.DRAFT,
            self.Status.APPROVED,
            self.Status.SCHEDULED,
            self.Status.PARTIALLY_PUBLISHED,
            self.Status.FAILED,
        )


class SocialPostTarget(models.Model):
    """Per-social-account publishing configuration, state, and result."""

    class Platform(models.TextChoices):
        FACEBOOK = 'FACEBOOK', _('Facebook Page')
        INSTAGRAM = 'INSTAGRAM', _('Instagram Professional')

    class MediaFormat(models.TextChoices):
        TEXT = 'TEXT', _('Text Post')
        LINK = 'LINK', _('Link Post')
        IMAGE = 'IMAGE', _('Single Image')
        CAROUSEL = 'CAROUSEL', _('Multi-Image / Carousel')
        VIDEO = 'VIDEO', _('Video Post')
        REEL = 'REEL', _('Instagram Reel')

    class TargetStatus(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        PENDING_APPROVAL = 'PENDING_APPROVAL', _('Pending Approval')
        APPROVED = 'APPROVED', _('Approved')
        SCHEDULED = 'SCHEDULED', _('Scheduled')
        PUBLISHING = 'PUBLISHING', _('Publishing')
        PUBLISHED = 'PUBLISHED', _('Published')
        FAILED = 'FAILED', _('Failed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    class DispatchOutcome(models.TextChoices):
        NONE = '', _('None')
        ACCEPTED = 'ACCEPTED', _('Published / Accepted by Provider')
        REJECTED = 'REJECTED', _('Rejected by Provider')
        UNKNOWN = 'UNKNOWN', _('Unknown / Ambiguous Timeout')
        RETRYABLE_FAILURE = 'RETRYABLE_FAILURE', _('Retryable Failure')
        TERMINAL_FAILURE = 'TERMINAL_FAILURE', _('Terminal Failure')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_post_targets',
        db_index=True,
    )
    post = models.ForeignKey(
        SocialPost,
        on_delete=models.CASCADE,
        related_name='targets',
        db_index=True,
    )
    channel_connection = models.ForeignKey(
        'integrations.ChannelConnection',
        on_delete=models.PROTECT,
        related_name='social_post_targets',
    )
    platform = models.CharField(_('platform'), max_length=20, choices=Platform.choices, db_index=True)
    media_format = models.CharField(
        _('media format'),
        max_length=20,
        choices=MediaFormat.choices,
        default=MediaFormat.TEXT,
    )
    caption = models.TextField(_('platform caption'), blank=True)
    hashtags = models.JSONField(_('platform hashtags'), default=list, blank=True)
    link_url = models.URLField(_('link URL'), blank=True)
    first_comment = models.TextField(_('first comment'), blank=True)
    media_assets = models.ManyToManyField(
        SocialMediaAsset,
        blank=True,
        related_name='post_targets',
    )
    media_config = models.JSONField(_('media ordering & config'), default=dict, blank=True)

    status = models.CharField(
        _('target status'),
        max_length=25,
        choices=TargetStatus.choices,
        default=TargetStatus.DRAFT,
        db_index=True,
    )
    dispatch_outcome = models.CharField(
        _('dispatch outcome'),
        max_length=25,
        choices=DispatchOutcome.choices,
        default=DispatchOutcome.NONE,
        blank=True,
        db_index=True,
    )
    idempotency_key = models.CharField(_('idempotency key'), max_length=140, blank=True, db_index=True)
    provider_post_id = models.CharField(_('provider post ID'), max_length=255, blank=True, db_index=True)
    provider_container_id = models.CharField(_('provider media container ID'), max_length=255, blank=True)
    provider_permalink = models.URLField(_('provider permalink'), blank=True)
    provider_response = models.JSONField(_('provider response snapshot'), default=dict, blank=True)

    # Retries & processing lease
    attempt_count = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=3)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.CharField(max_length=120, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    processing_token = models.CharField(max_length=64, blank=True)

    scheduled_at = models.DateTimeField(null=True, blank=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['post', 'channel_connection'],
                name='unique_social_post_target_connection',
            ),
            models.UniqueConstraint(
                fields=['business', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_social_target_idempotency_key',
            ),
            models.UniqueConstraint(
                fields=['business', 'platform', 'provider_post_id'],
                condition=~models.Q(provider_post_id=''),
                name='unique_social_target_provider_post_id',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'status', 'scheduled_at']),
            models.Index(fields=['status', 'lease_expires_at']),
            models.Index(fields=['status', 'next_retry_at']),
        ]
        verbose_name = _('social post target')
        verbose_name_plural = _('social post targets')

    def __str__(self) -> str:
        return f"{self.post.title} -> {self.channel_connection.display_name} ({self.status})"

    @property
    def effective_caption(self) -> str:
        return self.caption if self.caption else self.post.base_caption

    @property
    def effective_hashtags(self) -> list:
        return self.hashtags if self.hashtags else (self.post.base_hashtags or [])

    def rendered_text(self) -> str:
        body = (self.effective_caption or '').strip()
        tags = [f"#{t.lstrip('#')}" for t in (self.effective_hashtags or []) if str(t).strip()]
        if tags:
            tag_line = " ".join(tags)
            return f"{body}\n\n{tag_line}" if body else tag_line
        return body


class SocialPublishingAttempt(models.Model):
    """Immutable per-attempt publishing log preserving outcomes, container IDs, and retry decisions."""

    class RetryDecision(models.TextChoices):
        COMPLETED = 'COMPLETED', _('Completed')
        RETRY = 'RETRY', _('Scheduled for Retry')
        DO_NOT_RETRY = 'DO_NOT_RETRY', _('Do Not Retry (Terminal)')
        RECONCILE_REQUIRED = 'RECONCILE_REQUIRED', _('Unknown Outcome — Reconciliation Required')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_publishing_attempts',
        db_index=True,
    )
    target = models.ForeignKey(
        SocialPostTarget,
        on_delete=models.CASCADE,
        related_name='attempts',
        db_index=True,
    )
    attempt_number = models.PositiveIntegerField()
    attempt_identifier = models.CharField(max_length=120, unique=True)
    processing_token = models.CharField(max_length=64, blank=True)
    lease_expiration = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(
        max_length=25,
        choices=SocialPostTarget.DispatchOutcome.choices,
        default=SocialPostTarget.DispatchOutcome.NONE,
        db_index=True,
    )
    retry_decision = models.CharField(
        max_length=30,
        choices=RetryDecision.choices,
        default=RetryDecision.COMPLETED,
    )
    provider_response_reference = models.CharField(max_length=255, blank=True)
    provider_post_id = models.CharField(max_length=255, blank=True, db_index=True)
    provider_container_id = models.CharField(max_length=255, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    error_message = models.TextField(blank=True)
    request_context = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(
                fields=['target', 'attempt_number'],
                name='unique_social_target_attempt_number',
            ),
        ]
        verbose_name = _('social publishing attempt')
        verbose_name_plural = _('social publishing attempts')

    def __str__(self) -> str:
        return f"Attempt #{self.attempt_number} ({self.outcome}) -> Target #{self.target_id}"


class SocialPostApproval(models.Model):
    """Immutable approval decision & content-version audit history."""

    class Action(models.TextChoices):
        SUBMITTED = 'SUBMITTED', _('Submitted for Approval')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')
        CHANGES_REQUESTED = 'CHANGES_REQUESTED', _('Changes Requested')
        APPROVAL_INVALIDATED = 'APPROVAL_INVALIDATED', _('Approval Invalidated by Edit')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_post_approvals',
        db_index=True,
    )
    post = models.ForeignKey(
        SocialPost,
        on_delete=models.CASCADE,
        related_name='approvals',
        db_index=True,
    )
    action = models.CharField(max_length=30, choices=Action.choices, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='social_post_approval_actions',
    )
    comments = models.TextField(blank=True)
    content_version_reviewed = models.PositiveIntegerField(default=1)
    previous_snapshot = models.JSONField(default=dict, blank=True)
    current_snapshot = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name = _('social post approval')
        verbose_name_plural = _('social post approvals')


class SocialPostEvent(models.Model):
    """Immutable audit trail for post lifecycle, scheduling, publishing, and governance."""

    class EventType(models.TextChoices):
        CREATED = 'CREATED', _('Post Created')
        EDITED = 'EDITED', _('Post Edited')
        DUPLICATED = 'DUPLICATED', _('Post Duplicated')
        SUBMITTED_FOR_APPROVAL = 'SUBMITTED_FOR_APPROVAL', _('Submitted for Approval')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')
        CHANGES_REQUESTED = 'CHANGES_REQUESTED', _('Changes Requested')
        SCHEDULED = 'SCHEDULED', _('Scheduled')
        RESCHEDULED = 'RESCHEDULED', _('Rescheduled')
        PUBLISHING_STARTED = 'PUBLISHING_STARTED', _('Publishing Started')
        PUBLISHED = 'PUBLISHED', _('Published')
        PARTIALLY_PUBLISHED = 'PARTIALLY_PUBLISHED', _('Partially Published')
        FAILED = 'FAILED', _('Publishing Failed')
        RETRY_SCHEDULED = 'RETRY_SCHEDULED', _('Retry Scheduled')
        UNKNOWN_OUTCOME = 'UNKNOWN_OUTCOME', _('Unknown Provider Outcome')
        CANCELLED = 'CANCELLED', _('Cancelled')
        RECOVERY = 'RECOVERY', _('Queue Recovery Action')
        SUPERADMIN_SUSPENDED = 'SUPERADMIN_SUSPENDED', _('Super Admin Suspended Publishing')
        SUPERADMIN_RESTORED = 'SUPERADMIN_RESTORED', _('Super Admin Restored Publishing')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_post_events',
        db_index=True,
    )
    post = models.ForeignKey(
        SocialPost,
        on_delete=models.CASCADE,
        related_name='events',
        null=True,
        blank=True,
        db_index=True,
    )
    target = models.ForeignKey(
        SocialPostTarget,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='events',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='social_post_events',
    )
    event_type = models.CharField(max_length=35, choices=EventType.choices, db_index=True)
    details = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['business', 'event_type']),
            models.Index(fields=['post', 'event_type']),
        ]
        verbose_name = _('social post event')
        verbose_name_plural = _('social post events')


class SocialPostInsight(models.Model):
    """Provider-sourced engagement metrics with explicit availability & timestamp provenance."""

    class MetricSource(models.TextChoices):
        META_GRAPH_API = 'META_GRAPH_API', _('Meta Graph API')
        UNAVAILABLE = 'UNAVAILABLE', _('Unavailable from Provider')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='social_post_insights',
        db_index=True,
    )
    target = models.ForeignKey(
        SocialPostTarget,
        on_delete=models.CASCADE,
        related_name='insights',
        db_index=True,
    )
    platform = models.CharField(max_length=20, choices=SocialPostTarget.Platform.choices)
    provider_post_id = models.CharField(max_length=255, db_index=True)
    metric_source = models.CharField(
        max_length=30,
        choices=MetricSource.choices,
        default=MetricSource.META_GRAPH_API,
    )

    # Nullable integers distinguish unavailable metrics (None) from genuine zero (0)
    reach = models.PositiveIntegerField(null=True, blank=True)
    impressions = models.PositiveIntegerField(null=True, blank=True)
    engagement = models.PositiveIntegerField(null=True, blank=True)
    likes_reactions = models.PositiveIntegerField(null=True, blank=True)
    comments_count = models.PositiveIntegerField(null=True, blank=True)
    shares_count = models.PositiveIntegerField(null=True, blank=True)
    saves_count = models.PositiveIntegerField(null=True, blank=True)
    video_views = models.PositiveIntegerField(null=True, blank=True)

    raw_metrics = models.JSONField(default=dict, blank=True)
    metric_definitions = models.JSONField(default=dict, blank=True)
    provider_metric_timestamp = models.DateTimeField(null=True, blank=True)
    retrieved_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-retrieved_at']
        indexes = [
            models.Index(fields=['business', 'platform', 'retrieved_at']),
            models.Index(fields=['target', 'retrieved_at']),
        ]
        verbose_name = _('social post insight')
        verbose_name_plural = _('social post insights')

    @property
    def engagement_rate(self) -> Optional[Decimal]:
        denom = self.reach if (self.reach and self.reach > 0) else self.impressions
        if not denom or denom <= 0:
            return None
        total_eng = self.engagement
        if total_eng is None:
            parts = [v for v in (self.likes_reactions, self.comments_count, self.shares_count, self.saves_count) if v is not None]
            if not parts:
                return None
            total_eng = sum(parts)
        return ((Decimal(total_eng) / Decimal(denom)) * Decimal('100.00')).quantize(Decimal('0.01'))
