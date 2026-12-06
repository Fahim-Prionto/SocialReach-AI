from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Optional

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.integrations.encryption import decrypt_credential, encrypt_credential

logger = logging.getLogger(__name__)


class BusinessAISettings(models.Model):
    """
    Per-business AI configuration and behavioral rules.
    Every business has an independent configuration. Automatic replies are
    strictly disabled by default until explicitly enabled by business admin.
    """

    class Tone(models.TextChoices):
        FORMAL = 'FORMAL', _('Formal')
        FRIENDLY = 'FRIENDLY', _('Friendly')
        PROFESSIONAL = 'PROFESSIONAL', _('Professional')
        CONVERSATIONAL = 'CONVERSATIONAL', _('Conversational')
        CUSTOM = 'CUSTOM', _('Custom')

    class ResponseLength(models.TextChoices):
        CONCISE = 'CONCISE', _('Concise (1-2 sentences)')
        STANDARD = 'STANDARD', _('Standard (1-2 paragraphs)')
        DETAILED = 'DETAILED', _('Detailed (In-depth explanation)')

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='ai_settings',
        verbose_name=_('business'),
    )
    is_enabled = models.BooleanField(
        _('AI enabled'),
        default=True,
        help_text=_('Master toggle for all AI features (intent, suggestions, auto-reply).'),
    )
    assistant_name = models.CharField(
        _('assistant name'),
        max_length=100,
        default='SocialReach AI',
        help_text=_('Persona name used by the AI assistant.'),
    )
    business_display_name = models.CharField(
        _('business display name'),
        max_length=255,
        blank=True,
        help_text=_('Brand or store name mentioned in customer interactions.'),
    )
    default_language = models.CharField(
        _('default language'),
        max_length=20,
        default='en',
        help_text=_('Primary language (e.g. "en", "bn").'),
    )
    supported_languages = models.JSONField(
        _('supported languages'),
        default=list,
        blank=True,
        help_text=_('List of language codes supported (e.g. ["en", "bn", "bn-en"]).'),
    )
    communication_tone = models.CharField(
        _('communication tone'),
        max_length=20,
        choices=Tone.choices,
        default=Tone.FRIENDLY,
    )
    custom_tone_instruction = models.TextField(
        _('custom tone instruction'),
        blank=True,
        help_text=_('Specific guidance when Tone is CUSTOM (e.g. "Warm, empathetic, cheerful with emojis").'),
    )
    response_length = models.CharField(
        _('response length'),
        max_length=20,
        choices=ResponseLength.choices,
        default=ResponseLength.CONCISE,
    )
    welcome_message = models.TextField(
        _('welcome message'),
        blank=True,
        help_text=_('Greeting sent or suggested on first customer contact.'),
    )
    fallback_response = models.TextField(
        _('fallback response'),
        default='I apologize, but I am unable to answer that right now. I have alerted our team to assist you shortly.',
        help_text=_('Safe message returned when confidence is low or information is unavailable.'),
    )
    confidence_threshold = models.FloatField(
        _('confidence threshold'),
        default=0.70,
        help_text=_('Minimum AI confidence (0.0 to 1.0) required to dispatch or recommend answers.'),
    )
    auto_reply_enabled = models.BooleanField(
        _('automatic reply enabled'),
        default=False,
        help_text=_('Whether AI sends outbound messages automatically. Disabled by default.'),
    )
    suggestions_enabled = models.BooleanField(
        _('suggestions enabled'),
        default=True,
        help_text=_('Generate reply suggestions for human agents in the Unified Inbox.'),
    )
    human_handover_enabled = models.BooleanField(
        _('human handover enabled'),
        default=True,
        help_text=_('Automatically route conversations to human agents on escalation signals.'),
    )
    business_instructions = models.TextField(
        _('business instructions / knowledge context'),
        blank=True,
        help_text=_('Product catalogs, return policies, operating hours, pricing rules, and business FAQs.'),
    )
    restricted_topics = models.JSONField(
        _('restricted topics'),
        default=list,
        blank=True,
        help_text=_('Topics the AI must never discuss (e.g. ["legal advice", "internal pricing", "refund guarantees"]).'),
    )
    escalation_keywords = models.JSONField(
        _('escalation keywords'),
        default=list,
        blank=True,
        help_text=_('Keywords triggering instant human handover (e.g. ["human", "agent", "fraud", "complaint", "kotha bolte chai"]).'),
    )
    api_key_encrypted = models.TextField(
        _('encrypted API key'),
        blank=True,
        help_text=_('Optional business-specific OpenAI API key (encrypted at rest).'),
    )
    model_name = models.CharField(
        _('model name'),
        max_length=100,
        default='gpt-4o-mini',
        blank=True,
        help_text=_('Model identifier (e.g. gpt-4o-mini, gpt-4o).'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('business AI settings')
        verbose_name_plural = _('business AI settings')

    def __str__(self) -> str:
        return f"AI Settings for {self.business.name} (auto_reply={self.auto_reply_enabled})"

    def get_api_key(self) -> str:
        """Returns the decrypted custom API key, or system default from settings."""
        if self.api_key_encrypted:
            try:
                decrypted = decrypt_credential(self.api_key_encrypted)
                if decrypted:
                    return decrypted
            except Exception as exc:
                logger.warning("Failed to decrypt custom AI API key for business #%d: %s", self.business_id, exc)
        return getattr(settings, 'OPENAI_API_KEY', '')

    def set_api_key(self, raw_key: str) -> None:
        """Encrypts and persists a custom API key."""
        if raw_key:
            self.api_key_encrypted = encrypt_credential(raw_key.strip())
        else:
            self.api_key_encrypted = ''

    @classmethod
    def get_for_business(cls, business) -> BusinessAISettings:
        """Get or create safe default AI settings for a business."""
        settings_obj, _ = cls.objects.get_or_create(
            business=business,
            defaults={
                'business_display_name': business.name,
                'supported_languages': ['en', 'bn', 'bn-en'],
                'restricted_topics': ['medical advice', 'legal advice', 'internal company secrets'],
                'escalation_keywords': ['human', 'agent', 'operator', 'representative', 'supervisor', 'complaint', 'fraud', 'manush'],
                'auto_reply_enabled': False,
                'suggestions_enabled': True,
                'human_handover_enabled': True,
            },
        )
        return settings_obj


class AIConversationState(models.Model):
    """
    State tracking for a conversation thread: AI mode, sentiment, intent,
    language, active suggestion, and summary.
    """

    class ControlMode(models.TextChoices):
        AI_ACTIVE = 'AI_ACTIVE', _('AI Active')
        HUMAN_ACTIVE = 'HUMAN_ACTIVE', _('Human Active')
        HANDOVER_REQUESTED = 'HANDOVER_REQUESTED', _('Handover Requested')

    class Sentiment(models.TextChoices):
        POSITIVE = 'POSITIVE', _('Positive')
        NEUTRAL = 'NEUTRAL', _('Neutral')
        NEGATIVE = 'NEGATIVE', _('Negative')
        URGENT = 'URGENT', _('Urgent')

    conversation = models.OneToOneField(
        'unified_inbox.Conversation',
        on_delete=models.CASCADE,
        related_name='ai_state',
        verbose_name=_('conversation'),
    )
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='ai_conversation_states',
        verbose_name=_('business'),
    )
    mode = models.CharField(
        _('control mode'),
        max_length=30,
        choices=ControlMode.choices,
        default=ControlMode.AI_ACTIVE,
        db_index=True,
    )
    handover_reason = models.CharField(_('handover reason'), max_length=150, blank=True)
    handover_at = models.DateTimeField(_('handover requested at'), null=True, blank=True)
    handover_resolved_at = models.DateTimeField(_('handover resolved at'), null=True, blank=True)
    handover_resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_handovers',
        verbose_name=_('resolved by'),
    )

    detected_intent = models.CharField(
        _('detected intent'),
        max_length=100,
        default='GENERAL_INQUIRY',
        blank=True,
        db_index=True,
    )
    detected_sentiment = models.CharField(
        _('detected sentiment'),
        max_length=20,
        choices=Sentiment.choices,
        default=Sentiment.NEUTRAL,
        db_index=True,
    )
    detected_language = models.CharField(
        _('detected language'),
        max_length=30,
        default='en',
        blank=True,
    )
    conversation_summary = models.TextField(_('conversation summary'), blank=True)
    summary_updated_at = models.DateTimeField(_('summary updated at'), null=True, blank=True)

    last_suggestion = models.TextField(_('last suggested reply'), blank=True)
    last_suggestion_confidence = models.FloatField(_('last suggestion confidence'), null=True, blank=True)
    last_intent_confidence = models.FloatField(_('last intent confidence'), null=True, blank=True)

    metadata = models.JSONField(_('metadata'), default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('AI conversation state')
        verbose_name_plural = _('AI conversation states')
        indexes = [
            models.Index(fields=['business', 'mode']),
            models.Index(fields=['business', 'detected_sentiment']),
        ]

    def __str__(self) -> str:
        return f"AI State for Conv #{self.conversation_id} ({self.mode}, {self.detected_sentiment})"

    def trigger_handover(self, reason: str) -> None:
        """Transition conversation to HANDOVER_REQUESTED mode."""
        self.mode = self.ControlMode.HANDOVER_REQUESTED
        self.handover_reason = reason
        self.handover_at = timezone.now()
        self.save(update_fields=['mode', 'handover_reason', 'handover_at', 'updated_at'])

    def take_human_control(self, user=None) -> None:
        """Human agent actively claims control of the conversation."""
        self.mode = self.ControlMode.HUMAN_ACTIVE
        self.handover_resolved_at = timezone.now()
        if user:
            self.handover_resolved_by = user
        self.save(update_fields=['mode', 'handover_resolved_at', 'handover_resolved_by', 'updated_at'])

    def resume_ai_control(self) -> None:
        """Return conversation to autonomous / assisted AI control."""
        self.mode = self.ControlMode.AI_ACTIVE
        self.handover_reason = ''
        self.save(update_fields=['mode', 'handover_reason', 'updated_at'])


class AIMessageAnalysis(models.Model):
    """
    Granular AI analysis record saved per incoming customer Message.
    """
    message = models.OneToOneField(
        'unified_inbox.Message',
        on_delete=models.CASCADE,
        related_name='ai_analysis',
        verbose_name=_('message'),
    )
    conversation = models.ForeignKey(
        'unified_inbox.Conversation',
        on_delete=models.CASCADE,
        related_name='message_analyses',
        verbose_name=_('conversation'),
    )
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='message_analyses',
        verbose_name=_('business'),
    )
    detected_intent = models.CharField(_('intent'), max_length=100, blank=True)
    intent_confidence = models.FloatField(_('intent confidence'), default=0.0)
    detected_sentiment = models.CharField(_('sentiment'), max_length=20, blank=True)
    detected_language = models.CharField(_('language'), max_length=30, blank=True)
    suggested_reply = models.TextField(_('suggested reply'), blank=True)
    reply_confidence = models.FloatField(_('reply confidence'), default=0.0)
    requires_handover = models.BooleanField(_('requires handover'), default=False)
    handover_trigger = models.CharField(_('handover trigger'), max_length=100, blank=True)
    auto_replied = models.BooleanField(_('auto-replied'), default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('AI message analysis')
        verbose_name_plural = _('AI message analyses')

    def __str__(self) -> str:
        return f"Analysis for Msg #{self.message_id} ({self.detected_intent}, {self.detected_sentiment})"


class AIUsageLog(models.Model):
    """
    Audit and token telemetry record for every LLM interaction.
    Allows businesses and platform superadmins to monitor token usage and latency.
    """

    class ActionType(models.TextChoices):
        AUTO_REPLY = 'AUTO_REPLY', _('Automatic Reply')
        SUGGESTION = 'SUGGESTION', _('Suggested Reply')
        CLASSIFICATION = 'CLASSIFICATION', _('Intent & Sentiment Classification')
        SUMMARY = 'SUMMARY', _('Conversation Summary')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='ai_usage_logs',
        verbose_name=_('business'),
    )
    conversation = models.ForeignKey(
        'unified_inbox.Conversation',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ai_usage_logs',
        verbose_name=_('conversation'),
    )
    action_type = models.CharField(
        _('action type'),
        max_length=40,
        choices=ActionType.choices,
        db_index=True,
    )
    provider = models.CharField(_('provider'), max_length=50, default='OPENAI')
    model = models.CharField(_('model'), max_length=100)
    prompt_tokens = models.PositiveIntegerField(_('prompt tokens'), default=0)
    completion_tokens = models.PositiveIntegerField(_('completion tokens'), default=0)
    total_tokens = models.PositiveIntegerField(_('total tokens'), default=0)
    latency_ms = models.PositiveIntegerField(_('latency (ms)'), default=0)
    cost_usd = models.DecimalField(
        _('estimated cost (USD)'),
        max_digits=10,
        decimal_places=6,
        default=Decimal('0.000000'),
    )
    success = models.BooleanField(_('success'), default=True)
    error_message = models.TextField(_('error message'), blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('AI usage log')
        verbose_name_plural = _('AI usage logs')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'action_type', 'created_at']),
        ]

    def __str__(self) -> str:
        return f"AIUsage({self.business.name}, {self.action_type}, {self.total_tokens} toks)"


class AIFeedback(models.Model):
    """
    Feedback records provided by human agents on AI-generated suggestions.
    Tracks helpfulness ratings (thumbs up/down) and agent edits.
    """
    class Rating(models.TextChoices):
        HELPFUL = 'HELPFUL', _('Helpful (Thumbs Up)')
        UNHELPFUL = 'UNHELPFUL', _('Unhelpful (Thumbs Down)')
        EDITED = 'EDITED', _('Edited Before Sending')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='ai_feedback_records',
        verbose_name=_('business'),
    )
    conversation = models.ForeignKey(
        'unified_inbox.Conversation',
        on_delete=models.CASCADE,
        related_name='ai_feedback_records',
        verbose_name=_('conversation'),
    )
    message = models.ForeignKey(
        'unified_inbox.Message',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ai_feedback_records',
        verbose_name=_('message'),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ai_feedback_records',
        verbose_name=_('user'),
    )
    rating = models.CharField(
        _('rating'),
        max_length=20,
        choices=Rating.choices,
        db_index=True,
    )
    suggested_reply = models.TextField(_('original suggestion'), blank=True)
    edited_reply = models.TextField(_('edited reply text'), blank=True)
    comments = models.TextField(_('agent comments'), blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('AI feedback')
        verbose_name_plural = _('AI feedback records')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'rating', 'created_at']),
        ]

    def __str__(self) -> str:
        return f"AIFeedback({self.business.name}, {self.rating}, {self.created_at.strftime('%Y-%m-%d')})"
