"""
Forms for WhatsApp Business Cloud API connection setup.
"""
from __future__ import annotations

from django import forms


class WhatsAppConnectionForm(forms.Form):
    """
    Collects the credentials needed to connect a WhatsApp Business phone number.
    The access token is write-only — it is never echoed back or displayed.
    """

    display_name = forms.CharField(
        label='Connection Name',
        max_length=255,
        help_text='A friendly label, e.g. "Main Support Number".',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Main Support Number'}),
    )
    waba_id = forms.CharField(
        label='WhatsApp Business Account ID (WABA ID)',
        max_length=255,
        help_text='Found in Meta Business Suite → WhatsApp Manager.',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '123456789012345'}),
    )
    phone_number_id = forms.CharField(
        label='Phone Number ID',
        max_length=255,
        help_text='The numeric ID of the phone number, not the display number.',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '987654321098765'}),
    )
    display_phone_number = forms.CharField(
        label='Display Phone Number',
        max_length=30,
        required=False,
        help_text='Human-readable phone number, e.g. +1 555 123 4567.',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+1 555 123 4567'}),
    )
    access_token = forms.CharField(
        label='Permanent Access Token',
        help_text=(
            'System User access token from Meta Business Suite. '
            'This will be encrypted and stored securely. Never share it.'
        ),
        widget=forms.PasswordInput(
            render_value=False,
            attrs={'class': 'form-control', 'placeholder': 'EAA...'},
        ),
    )
    app_secret = forms.CharField(
        label='App Secret (optional)',
        required=False,
        help_text=(
            'Your Meta App Secret — used to validate inbound webhook HMAC signatures. '
            'Stored encrypted. Leave blank to use the global META_APP_SECRET setting.'
        ),
        widget=forms.PasswordInput(
            render_value=False,
            attrs={'class': 'form-control'},
        ),
    )


class FacebookManualConnectForm(forms.Form):
    """
    Allows connecting a Facebook Page directly with a Page Access Token (or System
    User token) without waiting for Meta OAuth App Review / Business Verification.
    """

    page_access_token = forms.CharField(
        label='Facebook Page Access Token',
        help_text=(
            'Paste your Page Access Token from Meta Business Suite (System Users) or Graph API Explorer. '
            'Stored encrypted at rest.'
        ),
        widget=forms.PasswordInput(
            render_value=False,
            attrs={
                'class': 'form-control',
                'placeholder': 'EAA...',
                'autocomplete': 'new-password',
                'data-lpignore': 'true',
            },
        ),
    )
    page_id = forms.CharField(
        label='Facebook Page ID (Optional)',
        max_length=100,
        required=False,
        help_text='Auto-detected from your token if left blank (required only if pasting a User/System token managing multiple pages).',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Auto-detected from token', 'autocomplete': 'off'}),
    )
    display_name = forms.CharField(
        label='Page Label (Optional)',
        max_length=255,
        required=False,
        help_text='Auto-filled with your real Facebook Page Name if left blank.',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Auto-filled from Facebook', 'autocomplete': 'off'}),
    )

    def clean_access_token(self):
        token = self.cleaned_data.get('access_token', '').strip()
        if not token:
            raise forms.ValidationError('Access token is required.')
        # Basic sanity — tokens are long alphanumeric strings
        if len(token) < 20:
            raise forms.ValidationError('Access token appears too short. Please check the value.')
        return token

    def clean_phone_number_id(self):
        pid = self.cleaned_data.get('phone_number_id', '').strip()
        if not pid.isdigit():
            raise forms.ValidationError('Phone Number ID must be a numeric string.')
        return pid

    def clean_waba_id(self):
        waba = self.cleaned_data.get('waba_id', '').strip()
        if not waba.isdigit():
            raise forms.ValidationError('WABA ID must be a numeric string.')
        return waba
