from django.contrib import admin
from apps.ai_assistant.models import (
    BusinessAISettings,
    AIConversationState,
    AIMessageAnalysis,
    AIUsageLog,
    AIFeedback,
)


@admin.register(BusinessAISettings)
class BusinessAISettingsAdmin(admin.ModelAdmin):
    list_display = ('business', 'assistant_name', 'is_enabled', 'auto_reply_enabled', 'human_handover_enabled', 'model_name', 'confidence_threshold')
    list_filter = ('is_enabled', 'auto_reply_enabled', 'human_handover_enabled', 'communication_tone')
    search_fields = ('business__name', 'assistant_name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(AIConversationState)
class AIConversationStateAdmin(admin.ModelAdmin):
    list_display = ('conversation', 'business', 'mode', 'detected_sentiment', 'detected_intent', 'detected_language', 'updated_at')
    list_filter = ('mode', 'detected_sentiment', 'detected_language')
    search_fields = ('conversation__id', 'business__name', 'handover_reason')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(AIMessageAnalysis)
class AIMessageAnalysisAdmin(admin.ModelAdmin):
    list_display = ('message', 'business', 'detected_intent', 'detected_sentiment', 'reply_confidence', 'requires_handover', 'auto_replied', 'created_at')
    list_filter = ('detected_sentiment', 'requires_handover', 'auto_replied')
    search_fields = ('business__name', 'detected_intent')
    readonly_fields = ('created_at',)


@admin.register(AIUsageLog)
class AIUsageLogAdmin(admin.ModelAdmin):
    list_display = ('business', 'action_type', 'provider', 'model', 'total_tokens', 'cost_usd', 'success', 'created_at')
    list_filter = ('action_type', 'provider', 'success', 'created_at')
    search_fields = ('business__name', 'model')
    readonly_fields = ('created_at',)


@admin.register(AIFeedback)
class AIFeedbackAdmin(admin.ModelAdmin):
    list_display = ('business', 'user', 'rating', 'created_at')
    list_filter = ('rating',)
    search_fields = ('business__name', 'user__email', 'comments')
    readonly_fields = ('created_at',)
