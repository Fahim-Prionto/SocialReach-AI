"""
Django Forms for SocialReach AI Knowledge Base.
Validates structured knowledge entries, document uploads, website sources, and settings.
"""
from __future__ import annotations

import os
from decimal import Decimal
from django import forms
from django.core.exceptions import ValidationError

from apps.knowledge_base.models import (
    KnowledgeDocument,
    KnowledgeItem,
    KnowledgeSettings,
    KnowledgeSource,
)


class FAQForm(forms.ModelForm):
    """Form for creating and editing Frequently Asked Questions."""
    question = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. What are your opening hours?'}),
        required=True,
        max_length=500,
    )
    answer = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Provide a detailed, accurate answer...'}),
        required=True,
    )
    category = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. General, Pricing, Delivery'}),
        required=False,
        max_length=100,
    )
    is_active = forms.BooleanField(
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        required=False,
        initial=True,
    )

    class Meta:
        model = KnowledgeItem
        fields = ['question', 'answer', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['category'].initial = self.instance.category

    def save(self, commit: bool = True):
        item = super().save(commit=False)
        cat = self.cleaned_data.get('category', '').strip()
        item.category = cat
        if commit:
            item.save()
        return item


class ProductForm(forms.ModelForm):
    """Form for managing Product knowledge."""
    name = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Product Name'}),
        required=True,
        max_length=255,
    )
    sku = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. PROD-101'}),
        required=False,
        max_length=100,
    )
    price = forms.DecimalField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '0.00', 'step': '0.01'}),
        required=False,
        min_value=Decimal('0.00'),
    )
    currency = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'BDT'}),
        required=False,
        initial='BDT',
        max_length=10,
    )
    category = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Electronics, Clothing'}),
        required=False,
        max_length=100,
    )
    availability_status = forms.ChoiceField(
        choices=KnowledgeItem.ProductAvailability.choices,
        widget=forms.Select(attrs={'class': 'form-select'}),
        required=False,
        initial=KnowledgeItem.ProductAvailability.IN_STOCK,
        label="Stock Status",
    )
    content = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Features, specifications, availability details...'}),
        required=False,
        label="Description",
    )
    product_url = forms.URLField(
        widget=forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://example.com/products/item'}),
        required=False,
        label="Product URL",
    )
    is_active = forms.BooleanField(
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        required=False,
        initial=True,
    )

    class Meta:
        model = KnowledgeItem
        fields = ['sku', 'price', 'currency', 'availability_status', 'product_url', 'content', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['name'].initial = self.instance.name
            self.fields['category'].initial = self.instance.category

    def save(self, commit: bool = True):
        item = super().save(commit=False)
        # Store name in additional_data temporarily; source.title is set in the view after source is assigned
        item._pending_name = self.cleaned_data.get('name', '').strip()
        item.category = self.cleaned_data.get('category', '').strip()
        if commit:
            item.save()
            if item.source and item._pending_name:
                item.source.title = item._pending_name
                item.source.save(update_fields=['title', 'updated_at'])
        return item


class ServiceForm(forms.ModelForm):
    """Form for managing Service knowledge."""
    name = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Service Name'}),
        required=True,
        max_length=255,
    )
    price = forms.DecimalField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '0.00', 'step': '0.01'}),
        required=False,
        min_value=Decimal('0.00'),
    )
    currency = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'BDT'}),
        required=False,
        initial='BDT',
        max_length=10,
    )
    duration_minutes = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 60'}),
        required=False,
        min_value=1,
    )
    content = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Service scope, deliverables, requirements...'}),
        required=False,
        label="Description",
    )
    service_terms = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'Booking conditions, cancellation terms...'}),
        required=False,
        label="Terms",
    )
    is_active = forms.BooleanField(
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        required=False,
        initial=True,
    )

    class Meta:
        model = KnowledgeItem
        fields = ['price', 'currency', 'duration_minutes', 'content', 'service_terms', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['name'].initial = self.instance.name

    def save(self, commit: bool = True):
        item = super().save(commit=False)
        item._pending_name = self.cleaned_data.get('name', '').strip()
        if commit:
            item.save()
            if item.source and item._pending_name:
                item.source.title = item._pending_name
                item.source.save(update_fields=['title', 'updated_at'])
        return item


class PolicyForm(forms.ModelForm):
    """Form for managing Policy knowledge."""
    name = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Policy Title (e.g. 7-Day Return Policy)'}),
        required=True,
        max_length=255,
    )
    policy_type = forms.ChoiceField(
        choices=KnowledgeItem.PolicyType.choices,
        widget=forms.Select(attrs={'class': 'form-select'}),
        required=False,
        initial=KnowledgeItem.PolicyType.RETURN,
    )
    content = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 6, 'placeholder': 'Full text of the policy terms, conditions, exceptions...'}),
        required=True,
        label="Description",
    )
    effective_date = forms.DateField(
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
        required=False,
    )
    is_active = forms.BooleanField(
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        required=False,
        initial=True,
    )

    class Meta:
        model = KnowledgeItem
        fields = ['policy_type', 'content', 'effective_date', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['name'].initial = self.instance.name

    def save(self, commit: bool = True):
        item = super().save(commit=False)
        item._pending_name = self.cleaned_data.get('name', '').strip()
        if commit:
            item.save()
            if item.source and item._pending_name:
                item.source.title = item._pending_name
                item.source.save(update_fields=['title', 'updated_at'])
        return item


class DocumentUploadForm(forms.Form):
    """Form for uploading knowledge documents."""
    ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.csv', '.txt', '.md'}

    title = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Document Title (optional)'}),
        required=False,
        max_length=255,
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'Brief description of contents...'}),
        required=False,
    )
    file = forms.FileField(
        widget=forms.FileInput(attrs={'class': 'form-control', 'accept': '.pdf,.docx,.xlsx,.csv,.txt,.md'}),
        required=True,
    )

    def clean_file(self):
        uploaded_file = self.cleaned_data['file']
        ext = os.path.splitext(uploaded_file.name)[1].lower()
        if ext not in self.ALLOWED_EXTENSIONS:
            raise ValidationError(f"Unsupported file format '{ext}'. Allowed: PDF, DOCX, XLSX, CSV, TXT, MD.")
        if uploaded_file.size > 25 * 1024 * 1024:
            raise ValidationError("File size exceeds 25 MB maximum limit.")
        return uploaded_file


class WebsiteSourceForm(forms.Form):
    """Form for adding and crawling external website sources."""
    title = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Official Documentation / Pricing Page'}),
        required=False,
        max_length=255,
    )
    website_url = forms.URLField(
        widget=forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://example.com/faq'}),
        required=True,
    )


class KnowledgeSettingsForm(forms.ModelForm):
    """Form for configuring tenant-specific RAG and chunking settings."""
    chunk_size = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        min_value=200,
        max_value=2000,
        help_text="Target chunk size in tokens (recommended: 800)",
    )
    chunk_overlap = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        min_value=0,
        max_value=500,
        help_text="Token overlap between consecutive chunks (recommended: 120)",
    )
    relevance_threshold = forms.FloatField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
        min_value=0.0,
        max_value=1.0,
        help_text="Minimum cosine similarity required to include chunk in context (default: 0.65)",
    )
    top_k_chunks = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        min_value=1,
        max_value=10,
        help_text="Maximum chunks injected into AI prompt (default: 4)",
    )
    max_upload_size_mb = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control'}),
        min_value=1,
        max_value=50,
        help_text="Maximum file upload limit in Megabytes",
    )

    class Meta:
        model = KnowledgeSettings
        fields = [
            'chunk_size',
            'chunk_overlap',
            'relevance_threshold',
            'top_k_chunks',
            'max_upload_size_mb',
        ]


class KnowledgeTestingForm(forms.Form):
    """Interactive RAG simulation tester."""
    query = forms.CharField(
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ask a customer question to test knowledge retrieval...'}),
        required=True,
    )
    top_k = forms.IntegerField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '4'}),
        required=False,
        initial=4,
        min_value=1,
        max_value=10,
    )
    similarity_threshold = forms.FloatField(
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '0.65', 'step': '0.01'}),
        required=False,
        initial=0.65,
        min_value=0.0,
        max_value=1.0,
    )


class CSVImportForm(forms.Form):
    """Form for importing items via CSV."""
    csv_file = forms.FileField(
        widget=forms.FileInput(attrs={'class': 'form-control', 'accept': '.csv'}),
        required=True,
    )
