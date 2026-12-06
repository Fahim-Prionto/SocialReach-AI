import os
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from .models import Business

COMMON_TIMEZONES = [
    ('UTC', 'UTC (Coordinated Universal Time)'),
    ('America/New_York', 'Eastern Time (US & Canada) (UTC-5)'),
    ('America/Chicago', 'Central Time (US & Canada) (UTC-6)'),
    ('America/Denver', 'Mountain Time (US & Canada) (UTC-7)'),
    ('America/Los_Angeles', 'Pacific Time (US & Canada) (UTC-8)'),
    ('Europe/London', 'London, Edinburgh, Dublin (UTC+0)'),
    ('Europe/Paris', 'Paris, Berlin, Amsterdam, Rome (UTC+1)'),
    ('Asia/Dubai', 'Dubai, Abu Dhabi, Muscat (UTC+4)'),
    ('Asia/Dhaka', 'Dhaka, Astana (UTC+6)'),
    ('Asia/Singapore', 'Singapore, Kuala Lumpur, Hong Kong (UTC+8)'),
    ('Asia/Tokyo', 'Tokyo, Seoul (UTC+9)'),
    ('Australia/Sydney', 'Sydney, Melbourne (UTC+10)'),
]

LANGUAGE_CHOICES = [
    ('en', 'English (US)'),
    ('es', 'Español (Spanish)'),
    ('fr', 'Français (French)'),
    ('de', 'Deutsch (German)'),
    ('ar', 'العربية (Arabic)'),
    ('bn', 'বাংলা (Bengali)'),
]


class BusinessProfileForm(forms.ModelForm):
    class Meta:
        model = Business
        fields = ['name', 'logo', 'email', 'phone_number', 'website', 'address', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Business Name'}),
            'logo': forms.ClearableFileInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'business@example.com'}),
            'phone_number': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+1 (555) 000-0000'}),
            'website': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://yourbusiness.com'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Physical Address / Headquarters'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Describe your business, services, and target audience...'}),
        }

    def clean_logo(self):
        logo = self.cleaned_data.get('logo')
        if logo and hasattr(logo, 'size'):
            # Max 5MB
            if logo.size > 5 * 1024 * 1024:
                raise ValidationError(_('Logo image must be smaller than 5MB.'))
            ext = os.path.splitext(logo.name)[1].lower()
            if ext not in ['.jpg', '.jpeg', '.png', '.webp', '.svg']:
                raise ValidationError(_('Allowed image formats: JPG, PNG, WEBP, SVG.'))
        return logo


class BusinessSettingsForm(forms.ModelForm):
    timezone = forms.ChoiceField(
        choices=COMMON_TIMEZONES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    language = forms.ChoiceField(
        choices=LANGUAGE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    notification_email = forms.BooleanField(
        required=False,
        label=_('Send email alerts for critical business notifications'),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    class Meta:
        model = Business
        fields = ['timezone', 'language', 'notification_email']
