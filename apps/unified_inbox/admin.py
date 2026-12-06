from django.contrib import admin

from apps.unified_inbox.models import (
    Conversation,
    Message,
    MessageAttachment,
    MessageStatusEvent,
    WebhookEvent,
)


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ['id', 'business', 'contact', 'channel_type', 'status', 'priority', 'assigned_to', 'last_message_at', 'unread_count']
    list_filter = ['channel_type', 'status', 'priority', 'business']
    search_fields = ['contact__full_name', 'contact__phone_number']
    readonly_fields = ['created_at', 'updated_at', 'last_message_at']
    raw_id_fields = ['contact', 'assigned_to', 'channel_connection']


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ['id', 'conversation', 'direction', 'sender_type', 'message_type', 'delivery_status', 'is_internal_note', 'created_at']
    list_filter = ['direction', 'sender_type', 'message_type', 'delivery_status', 'is_internal_note']
    search_fields = ['text_content', 'external_message_id']
    readonly_fields = ['created_at', 'updated_at', 'sent_at', 'delivered_at', 'read_at', 'failed_at']
    # raw_payload intentionally excluded from list_display — it may contain user data
    exclude = ['raw_payload']
    raw_id_fields = ['conversation', 'sender_user', 'sender_contact', 'reply_to_message']


@admin.register(MessageStatusEvent)
class MessageStatusEventAdmin(admin.ModelAdmin):
    list_display = ['id', 'message', 'external_status', 'event_timestamp', 'created_at']
    list_filter = ['external_status']
    readonly_fields = ['created_at']
    raw_id_fields = ['message']


@admin.register(MessageAttachment)
class MessageAttachmentAdmin(admin.ModelAdmin):
    list_display = ['id', 'message', 'media_type', 'file_name', 'mime_type', 'file_size', 'created_at']
    raw_id_fields = ['message']


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ['id', 'provider', 'processing_status', 'business', 'retry_count', 'received_at', 'processed_at']
    list_filter = ['provider', 'processing_status']
    readonly_fields = ['received_at', 'processed_at', 'dedup_key', 'retry_count']
    # payload is excluded from list to avoid performance issues with large JSON
    exclude = ['payload']
    raw_id_fields = ['channel_connection', 'business']
