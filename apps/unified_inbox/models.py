from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.integrations.models import ChannelConnection


class Conversation(models.Model):
    """A single thread of communication between a business and a contact."""

    class Status(models.TextChoices):
        OPEN = 'OPEN', _('Open')
        PENDING = 'PENDING', _('Pending')
        RESOLVED = 'RESOLVED', _('Resolved')
        CLOSED = 'CLOSED', _('Closed')

    class Priority(models.TextChoices):
        LOW = 'LOW', _('Low')
        NORMAL = 'NORMAL', _('Normal')
        HIGH = 'HIGH', _('High')
        URGENT = 'URGENT', _('Urgent')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='conversations',
        verbose_name=_('business'),
        db_index=True,
    )
    channel_connection = models.ForeignKey(
        ChannelConnection,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conversations',
        verbose_name=_('channel connection'),
    )
    contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conversations',
        verbose_name=_('contact'),
    )
    external_conversation_id = models.CharField(
        _('external conversation ID'),
        max_length=255,
        null=True,
        blank=True,
    )
    channel_type = models.CharField(
        _('channel type'),
        max_length=30,
        choices=ChannelConnection.ChannelType.choices,
        default=ChannelConnection.ChannelType.WHATSAPP,
        db_index=True,
    )
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    priority = models.CharField(
        _('priority'),
        max_length=10,
        choices=Priority.choices,
        default=Priority.NORMAL,
        db_index=True,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_conversations',
        verbose_name=_('assigned to'),
    )
    subject = models.CharField(_('subject'), max_length=255, blank=True)
    last_message_at = models.DateTimeField(
        _('last message at'), null=True, blank=True, db_index=True
    )
    last_message_preview = models.CharField(
        _('last message preview'), max_length=255, blank=True
    )
    unread_count = models.PositiveIntegerField(_('unread count'), default=0)
    is_archived = models.BooleanField(_('archived'), default=False)
    is_starred = models.BooleanField(_('starred'), default=False)
    metadata = models.JSONField(
        _('metadata'),
        default=dict,
        blank=True,
        help_text=_('Contextual metadata, e.g. ad referral (Click-to-Messenger/Direct) or campaign info.'),
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        verbose_name = _('conversation')
        verbose_name_plural = _('conversations')
        ordering = ['-last_message_at', '-created_at']
        constraints = [
            # One conversation per (business, channel_connection, contact)
            models.UniqueConstraint(
                fields=['business', 'channel_connection', 'contact'],
                name='unique_conversation_per_business_channel_contact',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'status', 'last_message_at']),
            models.Index(fields=['business', 'channel_type', 'status']),
            models.Index(fields=['business', 'assigned_to', 'status']),
        ]

    def __str__(self) -> str:
        contact_name = self.contact.full_name if self.contact else 'Unknown'
        return f"Conversation #{self.pk} — {contact_name} ({self.channel_type})"

    def increment_unread(self) -> None:
        self.unread_count = models.F('unread_count') + 1

    def reset_unread(self) -> None:
        self.unread_count = 0


class Message(models.Model):
    """A single message within a Conversation."""

    class SenderType(models.TextChoices):
        CONTACT = 'CONTACT', _('Contact')
        TEAM_MEMBER = 'TEAM_MEMBER', _('Team Member')
        SYSTEM = 'SYSTEM', _('System')

    class Direction(models.TextChoices):
        INBOUND = 'INBOUND', _('Inbound')
        OUTBOUND = 'OUTBOUND', _('Outbound')

    class MessageType(models.TextChoices):
        TEXT = 'TEXT', _('Text')
        IMAGE = 'IMAGE', _('Image')
        DOCUMENT = 'DOCUMENT', _('Document')
        AUDIO = 'AUDIO', _('Audio')
        VIDEO = 'VIDEO', _('Video')
        STICKER = 'STICKER', _('Sticker')
        LOCATION = 'LOCATION', _('Location')
        TEMPLATE = 'TEMPLATE', _('Template')
        INTERACTIVE = 'INTERACTIVE', _('Interactive')
        UNKNOWN = 'UNKNOWN', _('Unknown')

    class DeliveryStatus(models.TextChoices):
        RECEIVED = 'RECEIVED', _('Received')
        QUEUED = 'QUEUED', _('Queued')
        SENT = 'SENT', _('Sent')
        DELIVERED = 'DELIVERED', _('Delivered')
        READ = 'READ', _('Read')
        FAILED = 'FAILED', _('Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name=_('business'),
    )
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name=_('conversation'),
    )
    external_message_id = models.CharField(
        _('external message ID'),
        max_length=255,
        null=True,
        blank=True,
        db_index=True,
    )
    sender_type = models.CharField(
        _('sender type'),
        max_length=20,
        choices=SenderType.choices,
        default=SenderType.CONTACT,
    )
    sender_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_messages',
        verbose_name=_('sender (user)'),
    )
    sender_contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_messages',
        verbose_name=_('sender (contact)'),
    )
    direction = models.CharField(
        _('direction'),
        max_length=10,
        choices=Direction.choices,
        db_index=True,
    )
    message_type = models.CharField(
        _('message type'),
        max_length=20,
        choices=MessageType.choices,
        default=MessageType.TEXT,
    )
    text_content = models.TextField(_('text content'), blank=True)
    media_url = models.CharField(_('media URL'), max_length=1024, blank=True)
    external_media_id = models.CharField(_('external media ID'), max_length=255, blank=True)
    reply_to_message = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='replies',
        verbose_name=_('reply to'),
    )
    # Raw webhook payload — never exposed through public API
    raw_payload = models.JSONField(_('raw payload'), default=dict)

    delivery_status = models.CharField(
        _('delivery status'),
        max_length=20,
        choices=DeliveryStatus.choices,
        default=DeliveryStatus.RECEIVED,
    )
    sent_at = models.DateTimeField(_('sent at'), null=True, blank=True)
    delivered_at = models.DateTimeField(_('delivered at'), null=True, blank=True)
    read_at = models.DateTimeField(_('read at'), null=True, blank=True)
    failed_at = models.DateTimeField(_('failed at'), null=True, blank=True)
    error_code = models.CharField(_('error code'), max_length=50, blank=True)
    error_message = models.TextField(_('error message'), blank=True)

    is_internal_note = models.BooleanField(
        _('internal note'),
        default=False,
        help_text=_('Internal notes are visible to team members only and never sent to the customer.'),
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        verbose_name = _('message')
        verbose_name_plural = _('messages')
        ordering = ['created_at']
        constraints = [
            # Prevent duplicate inbound messages from the same provider
            models.UniqueConstraint(
                fields=['external_message_id', 'business'],
                condition=models.Q(external_message_id__isnull=False),
                name='unique_external_message_per_business',
            ),
        ]
        indexes = [
            models.Index(fields=['conversation', 'created_at']),
            models.Index(fields=['business', 'direction', 'delivery_status']),
        ]

    def __str__(self) -> str:
        preview = self.text_content[:40] if self.text_content else f'[{self.message_type}]'
        return f"Message #{self.pk} ({self.direction}): {preview}"


class MessageStatusEvent(models.Model):
    """Immutable record of each delivery status update from the channel provider."""

    message = models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        related_name='status_events',
        verbose_name=_('message'),
    )
    external_status = models.CharField(_('external status'), max_length=50)
    event_timestamp = models.DateTimeField(_('event timestamp'))
    error_code = models.CharField(_('error code'), max_length=50, blank=True)
    error_details = models.CharField(_('error details'), max_length=255, blank=True)
    raw_event = models.JSONField(_('raw event'), default=dict)
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)

    class Meta:
        verbose_name = _('message status event')
        verbose_name_plural = _('message status events')
        ordering = ['event_timestamp']

    def __str__(self) -> str:
        return f"StatusEvent #{self.pk} — {self.external_status} @ {self.event_timestamp}"


class MessageAttachment(models.Model):
    """A file attachment associated with a Message."""

    message = models.ForeignKey(
        Message,
        on_delete=models.CASCADE,
        related_name='attachments',
        verbose_name=_('message'),
    )
    file = models.FileField(
        _('file'),
        upload_to='attachments/%Y/%m/%d/',
        null=True,
        blank=True,
    )
    external_media_id = models.CharField(_('external media ID'), max_length=255, blank=True)
    file_name = models.CharField(_('file name'), max_length=255, blank=True)
    mime_type = models.CharField(_('MIME type'), max_length=100, blank=True)
    file_size = models.PositiveIntegerField(_('file size (bytes)'), null=True, blank=True)
    media_type = models.CharField(
        _('media type'),
        max_length=20,
        choices=[
            ('IMAGE', _('Image')),
            ('DOCUMENT', _('Document')),
            ('AUDIO', _('Audio')),
            ('VIDEO', _('Video')),
            ('STICKER', _('Sticker')),
        ],
        blank=True,
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)

    class Meta:
        verbose_name = _('message attachment')
        verbose_name_plural = _('message attachments')

    def __str__(self) -> str:
        return self.file_name or f"Attachment #{self.pk}"


class WebhookEvent(models.Model):
    """
    Durable record of every inbound webhook call.
    Enables idempotent processing and retry on failure (via management command).
    """

    class Status(models.TextChoices):
        RECEIVED = 'RECEIVED', _('Received')
        PROCESSING = 'PROCESSING', _('Processing')
        PROCESSED = 'PROCESSED', _('Processed')
        FAILED = 'FAILED', _('Failed')
        IGNORED = 'IGNORED', _('Ignored')

    provider = models.CharField(_('provider'), max_length=30, default='whatsapp', db_index=True)
    # SHA-256 of the raw request body — used to detect and discard duplicates
    dedup_key = models.CharField(
        _('dedup key'), max_length=64, unique=True, db_index=True
    )
    channel_connection = models.ForeignKey(
        ChannelConnection,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='webhook_events',
        verbose_name=_('channel connection'),
    )
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='webhook_events',
        verbose_name=_('business'),
    )
    # Full parsed payload — never expose via public API
    payload = models.JSONField(_('payload'))
    processing_status = models.CharField(
        _('processing status'),
        max_length=20,
        choices=Status.choices,
        default=Status.RECEIVED,
        db_index=True,
    )
    received_at = models.DateTimeField(_('received at'), auto_now_add=True)
    processed_at = models.DateTimeField(_('processed at'), null=True, blank=True)
    retry_count = models.PositiveIntegerField(_('retry count'), default=0)
    last_error = models.TextField(_('last error'), blank=True)

    class Meta:
        verbose_name = _('webhook event')
        verbose_name_plural = _('webhook events')
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['provider', 'processing_status', 'received_at']),
        ]

    def __str__(self) -> str:
        return f"WebhookEvent #{self.pk} ({self.provider} / {self.processing_status})"

    def mark_processed(self) -> None:
        self.processing_status = self.Status.PROCESSED
        self.processed_at = timezone.now()

    def mark_failed(self, error: str) -> None:
        self.processing_status = self.Status.FAILED
        self.last_error = error
        self.retry_count += 1

    def mark_ignored(self) -> None:
        self.processing_status = self.Status.IGNORED
        self.processed_at = timezone.now()
