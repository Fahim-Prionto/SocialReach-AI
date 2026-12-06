from django import forms
from django.utils.translation import gettext_lazy as _
from apps.businesses.models import BusinessMembership


class TeamInviteForm(forms.Form):
    ROLE_CHOICES = [
        (BusinessMembership.Role.MANAGER, _('Manager')),
        (BusinessMembership.Role.CUSTOMER_SUPPORT, _('Customer Support')),
        (BusinessMembership.Role.SALES_AGENT, _('Sales Agent')),
        (BusinessMembership.Role.CONTENT_MANAGER, _('Content Manager')),
        (BusinessMembership.Role.READ_ONLY, _('Read Only')),
    ]

    email = forms.EmailField(
        label=_('Email Address'),
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'colleague@company.com'}),
    )
    first_name = forms.CharField(
        label=_('First Name'),
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'First Name'}),
    )
    last_name = forms.CharField(
        label=_('Last Name'),
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Last Name'}),
    )
    role = forms.ChoiceField(
        label=_('Membership Role'),
        choices=ROLE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )


class AcceptInvitationForm(forms.Form):
    first_name = forms.CharField(
        label=_('First Name'),
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Your First Name'}),
    )
    last_name = forms.CharField(
        label=_('Last Name'),
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Your Last Name'}),
    )
    password = forms.CharField(
        label=_('Password'),
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Create Password'}),
    )
    confirm_password = forms.CharField(
        label=_('Confirm Password'),
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Confirm Password'}),
    )

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get('password')
        p2 = cleaned_data.get('confirm_password')
        if p1 and p2 and p1 != p2:
            self.add_error('confirm_password', _('Passwords do not match.'))
        return cleaned_data
