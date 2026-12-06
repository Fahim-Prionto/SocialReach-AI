"""
DRF serializers for the Unified Inbox API.
Sensitive fields (raw_payload, access tokens) are NEVER included.
"""
from __future__ import annotations

from rest_framework import serializers

from apps.unified_inbox.models import Conversation, Message


class ConversationListSerializer(serializers.ModelSerializer):
    contact_name = serializers.SerializerMethodField()
    contact_phone = serializers.SerializerMethodField()
    assigned_to_name = serializers.SerializerMethodField()
    ai_mode = serializers.SerializerMethodField()
    detected_sentiment = serializers.SerializerMethodField()
    detected_intent = serializers.SerializerMethodField()

    class Meta:
        model = Conversation
        fields = [
            'id',
            'contact_name',
            'contact_phone',
            'channel_type',
            'status',
            'priority',
            'last_message_preview',
            'last_message_at',
            'unread_count',
            'assigned_to_name',
            'is_starred',
            'is_archived',
            'ai_mode',
            'detected_sentiment',
            'detected_intent',
            'created_at',
        ]

    def get_contact_name(self, obj):
        return obj.contact.full_name if obj.contact else 'Unknown'

    def get_contact_phone(self, obj):
        return obj.contact.phone_number if obj.contact else ''

    def get_assigned_to_name(self, obj):
        if obj.assigned_to:
            return obj.assigned_to.get_full_name() or obj.assigned_to.email
        return None

    def get_ai_mode(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.mode if state else 'AI_ACTIVE'

    def get_detected_sentiment(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.detected_sentiment if state else 'NEUTRAL'

    def get_detected_intent(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.detected_intent if state else ''


class ConversationDetailSerializer(ConversationListSerializer):
    channel_name = serializers.SerializerMethodField()
    display_phone_number = serializers.SerializerMethodField()
    detected_language = serializers.SerializerMethodField()
    conversation_summary = serializers.SerializerMethodField()
    last_suggestion = serializers.SerializerMethodField()
    handover_reason = serializers.SerializerMethodField()

    class Meta(ConversationListSerializer.Meta):
        fields = ConversationListSerializer.Meta.fields + [
            'channel_name',
            'display_phone_number',
            'subject',
            'detected_language',
            'conversation_summary',
            'last_suggestion',
            'handover_reason',
            'updated_at',
        ]

    def get_channel_name(self, obj):
        return obj.channel_connection.display_name if obj.channel_connection else ''

    def get_display_phone_number(self, obj):
        return obj.channel_connection.display_phone_number if obj.channel_connection else ''

    def get_detected_language(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.detected_language if state else 'en'

    def get_conversation_summary(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.conversation_summary if state else ''

    def get_last_suggestion(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.last_suggestion if state else ''

    def get_handover_reason(self, obj):
        state = getattr(obj, 'ai_state', None)
        return state.handover_reason if state else ''


class MessageSerializer(serializers.ModelSerializer):
    sender_name = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            'id',
            'sender_type',
            'sender_name',
            'direction',
            'message_type',
            'text_content',
            'media_url',
            'delivery_status',
            'is_internal_note',
            'sent_at',
            'delivered_at',
            'read_at',
            'failed_at',
            'error_code',
            'error_message',
            'created_at',
        ]
        # raw_payload intentionally excluded

    def get_sender_name(self, obj):
        if obj.sender_type == Message.SenderType.CONTACT and obj.sender_contact:
            return obj.sender_contact.full_name
        if obj.sender_type == Message.SenderType.TEAM_MEMBER and obj.sender_user:
            return obj.sender_user.get_full_name() or obj.sender_user.email
        return obj.sender_type
