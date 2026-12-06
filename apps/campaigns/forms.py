"""Forms for Campaign management, audience segments, and templates."""
from __future__ import annotations

from django import forms
from apps.campaigns.models import (
    Campaign, CampaignTemplate, AudienceSegment, CampaignSettings
)
from apps.campaigns.services.attachment_security import validate_campaign_attachment
from apps.integrations.models import ChannelConnection


class CampaignWizardForm(forms.ModelForm):
    """Form for creating and editing campaigns through the creation wizard."""

    class Meta:
        model = Campaign
        fields = [
            'name', 'description', 'objective', 'campaign_type',
            'channel_type', 'channel_connection',
            'audience_segment',
            'template', 'message_body', 'media_url', 'media_file',
            'cta_title', 'cta_url',
            'whatsapp_template_name', 'whatsapp_template_language',
            'scheduled_at', 'timezone',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., Summer Flash Sale 2026'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'Optional internal notes...'}),
            'objective': forms.Select(attrs={'class': 'form-select'}),
            'campaign_type': forms.Select(attrs={'class': 'form-select'}),
            'channel_type': forms.Select(attrs={'class': 'form-select', 'id': 'channelTypeSelect'}),
            'channel_connection': forms.Select(attrs={'class': 'form-select'}),
            'audience_segment': forms.Select(attrs={'class': 'form-select'}),
            'template': forms.Select(attrs={'class': 'form-select'}),
            'message_body': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 5,
                'placeholder': 'Hello {{first_name}},\n\nWe have an exclusive offer for you from {{business_name}}!',
                'id': 'campaignMessageBody',
            }),
            'media_url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://example.com/promo-banner.jpg'}),
            'cta_title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., Claim 20% Discount'}),
            'cta_url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://example.com/shop'}),
            'whatsapp_template_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Meta template identifier (WhatsApp only)'}),
            'whatsapp_template_language': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'en'}),
            'scheduled_at': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'timezone': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'UTC'}),
        }

    def __init__(self, *args, business=None, **kwargs):
        self._business = business
        super().__init__(*args, **kwargs)
        if business:
            self.fields['channel_connection'].queryset = ChannelConnection.objects.filter(
                business=business, status='CONNECTED'
            )
            self.fields['audience_segment'].queryset = AudienceSegment.objects.filter(business=business)
            self.fields['template'].queryset = CampaignTemplate.objects.filter(business=business)
        self.fields['channel_connection'].required = True
        self.fields['message_body'].required = True

    def clean_media_file(self):
        uploaded_file = self.cleaned_data.get('media_file')
        if uploaded_file:
            channel_type = self.data.get('channel_type') or getattr(self.instance, 'channel_type', None)
            validate_campaign_attachment(uploaded_file, channel_type=channel_type)
        return uploaded_file

    def clean(self):
        cleaned = super().clean()
        channel_type = cleaned.get('channel_type')
        conn = cleaned.get('channel_connection')

        if channel_type == 'ALL':
            self.add_error('channel_type', "Please select a specific messaging channel (WhatsApp, Facebook, or Instagram).")

        if conn:
            if self._business and conn.business_id != self._business.id:
                self.add_error('channel_connection', "Selected channel connection does not belong to this business.")
            if channel_type and conn.channel_type != channel_type:
                self.add_error('channel_connection', f"Selected connection is for {conn.get_channel_type_display()}, not {channel_type}.")

        return cleaned


class CampaignTemplateForm(forms.ModelForm):
    """Form for authoring reusable campaign message templates."""

    class Meta:
        model = CampaignTemplate
        fields = [
            'name', 'description', 'category', 'channel_type',
            'content', 'media_url', 'cta_button_text', 'cta_button_url',
            'is_whatsapp_official', 'whatsapp_template_name', 'whatsapp_language',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'channel_type': forms.Select(attrs={'class': 'form-select'}),
            'content': forms.Textarea(attrs={'class': 'form-control', 'rows': 5}),
            'media_url': forms.URLInput(attrs={'class': 'form-control'}),
            'cta_button_text': forms.TextInput(attrs={'class': 'form-control'}),
            'cta_button_url': forms.URLInput(attrs={'class': 'form-control'}),
            'is_whatsapp_official': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'whatsapp_template_name': forms.TextInput(attrs={'class': 'form-control'}),
            'whatsapp_language': forms.TextInput(attrs={'class': 'form-control'}),
        }


class AudienceSegmentForm(forms.ModelForm):
    """Form for defining reusable audience segments."""

    class Meta:
        model = AudienceSegment
        fields = ['name', 'description', 'segment_type']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'segment_type': forms.Select(attrs={'class': 'form-select'}),
        }


class CampaignSettingsForm(forms.ModelForm):
    """Form for managing business campaign quota and compliance rules."""

    class Meta:
        model = CampaignSettings
        fields = [
            'monthly_message_quota', 'max_audience_size', 'max_active_campaigns',
            'rate_limit_per_minute', 'require_approval',
        ]
        widgets = {
            'monthly_message_quota': forms.NumberInput(attrs={'class': 'form-control'}),
            'max_audience_size': forms.NumberInput(attrs={'class': 'form-control'}),
            'max_active_campaigns': forms.NumberInput(attrs={'class': 'form-control'}),
            'rate_limit_per_minute': forms.NumberInput(attrs={'class': 'form-control'}),
            'require_approval': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
