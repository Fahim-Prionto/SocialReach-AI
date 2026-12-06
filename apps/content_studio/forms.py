"""Django forms for Content Studio settings, templates, categories, folders, and hashtag sets."""
from __future__ import annotations

from zoneinfo import available_timezones

from django import forms

from apps.content_studio.models import (
    ContentStudioSettings,
    HashtagCollection,
    SocialContentCategory,
    SocialContentTemplate,
    SocialMediaFolder,
)

COMMON_TIMEZONES = sorted(
    [
        'UTC', 'Asia/Dhaka', 'Asia/Kolkata', 'Asia/Singapore', 'Asia/Dubai',
        'Europe/London', 'Europe/Berlin', 'America/New_York', 'America/Chicago',
        'America/Denver', 'America/Los_Angeles', 'Australia/Sydney',
    ]
    + [tz for tz in ('Asia/Tokyo', 'Asia/Jakarta', 'Europe/Paris') if tz in available_timezones()]
)


class ContentStudioSettingsForm(forms.ModelForm):
    default_timezone = forms.ChoiceField(
        choices=[(tz, tz) for tz in COMMON_TIMEZONES],
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = ContentStudioSettings
        fields = ['require_approval', 'require_separation_of_duties', 'default_timezone']
        widgets = {
            'require_approval': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'require_separation_of_duties': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class SocialContentTemplateForm(forms.ModelForm):
    default_hashtags_csv = forms.CharField(
        label='Default Hashtags (comma or space separated)',
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '#marketing, #launch, #sale'}),
    )

    class Meta:
        model = SocialContentTemplate
        fields = ['name', 'description', 'category', 'default_caption']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Weekly Feature Spotlight'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'default_caption': forms.Textarea(attrs={'class': 'form-control', 'rows': 5}),
        }

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        if business is not None:
            self.fields['category'].queryset = SocialContentCategory.objects.filter(
                business=business, is_active=True
            )
        if self.instance and self.instance.pk and self.instance.default_hashtags:
            self.initial['default_hashtags_csv'] = ', '.join(
                f"#{t.lstrip('#')}" for t in self.instance.default_hashtags
            )


class SocialMediaFolderForm(forms.ModelForm):
    class Meta:
        model = SocialMediaFolder
        fields = ['name', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Folder name'}),
            'description': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional note'}),
        }


class SocialContentCategoryForm(forms.ModelForm):
    class Meta:
        model = SocialContentCategory
        fields = ['name', 'color', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Category name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
            'description': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional description'}),
        }


class HashtagCollectionForm(forms.ModelForm):
    hashtags_text = forms.CharField(
        label='Hashtags',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': '#brand #promo #socialmedia'}),
    )

    class Meta:
        model = HashtagCollection
        fields = ['name', 'category']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Collection name'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        if business is not None:
            self.fields['category'].queryset = SocialContentCategory.objects.filter(
                business=business, is_active=True
            )
