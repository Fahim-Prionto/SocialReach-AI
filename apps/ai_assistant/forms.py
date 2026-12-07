from __future__ import annotations

import json
from django import forms
from apps.ai_assistant.models import BusinessAISettings


class BusinessAISettingsForm(forms.ModelForm):
    """
    Configuration form for a tenant's AI Intelligence Engine settings.
    """
    supported_languages_raw = forms.CharField(
        label='Supported Languages (comma-separated)',
        required=False,
        help_text='e.g. en, bn, bn-en',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'en, bn, bn-en'}),
    )
    restricted_topics_raw = forms.CharField(
        label='Restricted Topics (comma-separated)',
        required=False,
        help_text='Topics the AI must never discuss (e.g. refund guarantees, internal pricing, medical advice).',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'internal pricing, legal advice, refund guarantees'}),
    )
    escalation_keywords_raw = forms.CharField(
        label='Escalation Keywords (comma-separated)',
        required=False,
        help_text='Words that trigger immediate handover to a human agent.',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'human, agent, representative, complaint, fraud, manush'}),
    )
    custom_api_key = forms.CharField(
        label='Custom OpenAI API Key (Optional)',
        required=False,
        help_text='Leave blank to use platform default key. Encrypted at rest.',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Leave blank to use platform AI pool', 'autocomplete': 'new-password', 'data-lpignore': 'true'}),
    )

    class Meta:
        model = BusinessAISettings
        fields = [
            'is_enabled',
            'assistant_name',
            'business_display_name',
            'default_language',
            'communication_tone',
            'custom_tone_instruction',
            'response_length',
            'confidence_threshold',
            'auto_reply_enabled',
            'suggestions_enabled',
            'human_handover_enabled',
            'welcome_message',
            'fallback_response',
            'business_instructions',
            'model_name',
        ]
        widgets = {
            'is_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'auto_reply_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'suggestions_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'human_handover_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'assistant_name': forms.TextInput(attrs={'class': 'form-control'}),
            'business_display_name': forms.TextInput(attrs={'class': 'form-control'}),
            'default_language': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'en'}),
            'communication_tone': forms.Select(attrs={'class': 'form-select'}),
            'custom_tone_instruction': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Warm, empathetic, cheerful with emojis'}),
            'response_length': forms.Select(attrs={'class': 'form-select'}),
            'confidence_threshold': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.05', 'min': '0.1', 'max': '1.0'}),
            'model_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'gpt-4o-mini', 'autocomplete': 'off', 'data-lpignore': 'true'}),
            'welcome_message': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'fallback_response': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'business_instructions': forms.Textarea(attrs={'class': 'form-control', 'rows': 6, 'placeholder': 'Paste product catalogs, FAQs, pricing rules, operating hours, delivery policies...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            if self.instance.supported_languages:
                self.fields['supported_languages_raw'].initial = ", ".join(self.instance.supported_languages)
            if self.instance.restricted_topics:
                self.fields['restricted_topics_raw'].initial = ", ".join(self.instance.restricted_topics)
            if self.instance.escalation_keywords:
                self.fields['escalation_keywords_raw'].initial = ", ".join(self.instance.escalation_keywords)

    def clean_supported_languages_raw(self):
        data = self.cleaned_data.get('supported_languages_raw', '')
        return [lang.strip().lower() for lang in data.split(',') if lang.strip()]

    def clean_restricted_topics_raw(self):
        data = self.cleaned_data.get('restricted_topics_raw', '')
        return [t.strip().lower() for t in data.split(',') if t.strip()]

    def clean_escalation_keywords_raw(self):
        data = self.cleaned_data.get('escalation_keywords_raw', '')
        return [kw.strip().lower() for kw in data.split(',') if kw.strip()]

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.supported_languages = self.cleaned_data.get('supported_languages_raw', [])
        instance.restricted_topics = self.cleaned_data.get('restricted_topics_raw', [])
        instance.escalation_keywords = self.cleaned_data.get('escalation_keywords_raw', [])
        custom_key = self.cleaned_data.get('custom_api_key', '').strip()
        if custom_key:
            instance.set_api_key(custom_key)
        if commit:
            instance.save()
        return instance
