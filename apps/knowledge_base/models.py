from __future__ import annotations

import hashlib
import os
from decimal import Decimal
from typing import Any, Optional

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def knowledge_document_path(instance: 'KnowledgeDocument', filename: str) -> str:
    """Generate secure, tenant-isolated file path for uploaded documents."""
    ext = os.path.splitext(filename)[1].lower()
    hashed_name = hashlib.sha256(f"{instance.business_id}_{filename}_{timezone.now().timestamp()}".encode()).hexdigest()[:24]
    return f"knowledge_base/business_{instance.business_id}/{hashed_name}{ext}"


class KnowledgeSource(models.Model):
    """
    Top-level catalog of all knowledge sources belonging to a business.
    Can be a document, FAQ item, product, policy, website crawl, or general business info.
    """

    class SourceType(models.TextChoices):
        BUSINESS_INFO = 'BUSINESS_INFO', _('Business Information')
        FAQ = 'FAQ', _('Frequently Asked Question')
        PRODUCT = 'PRODUCT', _('Product Catalog')
        SERVICE = 'SERVICE', _('Service Catalog')
        POLICY = 'POLICY', _('Business Policy')
        DOCUMENT = 'DOCUMENT', _('Uploaded Document')
        WEBSITE = 'WEBSITE', _('Website Import')
        MANUAL_NOTE = 'MANUAL_NOTE', _('Custom Knowledge Note')

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        UPLOADED = 'UPLOADED', _('Uploaded')
        QUEUED = 'QUEUED', _('Queued for Indexing')
        PROCESSING = 'PROCESSING', _('Processing & Indexing')
        INDEXED = 'INDEXED', _('Indexed & Active')
        FAILED = 'FAILED', _('Indexing Failed')
        INACTIVE = 'INACTIVE', _('Inactive')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_sources',
        verbose_name=_('business'),
    )
    source_type = models.CharField(
        _('source type'),
        max_length=30,
        choices=SourceType.choices,
        db_index=True,
    )
    title = models.CharField(_('title'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    category = models.CharField(_('category'), max_length=100, blank=True, db_index=True)
    keywords = models.JSONField(_('keywords'), default=list, blank=True)
    language = models.CharField(_('language'), max_length=10, default='en')
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.INDEXED,
        db_index=True,
    )
    is_active = models.BooleanField(_('is active'), default=True, db_index=True)
    error_message = models.TextField(_('error message'), blank=True)
    metadata = models.JSONField(_('metadata'), default=dict, blank=True)
    indexed_at = models.DateTimeField(_('indexed at'), null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def last_indexed_at(self):
        return self.indexed_at

    @last_indexed_at.setter
    def last_indexed_at(self, val):
        self.indexed_at = val

    @property
    def chunk_count(self) -> int:
        return self.metadata.get('chunk_count', self.chunks.count())

    @chunk_count.setter
    def chunk_count(self, val: int):
        if self.metadata is None or not isinstance(self.metadata, dict):
            self.metadata = {}
        self.metadata['chunk_count'] = val

    @property
    def total_tokens(self) -> int:
        return self.metadata.get('total_tokens', 0)

    @total_tokens.setter
    def total_tokens(self, val: int):
        if self.metadata is None or not isinstance(self.metadata, dict):
            self.metadata = {}
        self.metadata['total_tokens'] = val

    @property
    def website_url(self) -> str:
        return self.metadata.get('website_url', '')

    @website_url.setter
    def website_url(self, val: str):
        if self.metadata is None or not isinstance(self.metadata, dict):
            self.metadata = {}
        self.metadata['website_url'] = val

    class Meta:
        verbose_name = _('knowledge source')
        verbose_name_plural = _('knowledge sources')
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['business', 'source_type', 'is_active']),
            models.Index(fields=['business', 'status']),
        ]

    def __str__(self) -> str:
        return f"[{self.get_source_type_display()}] {self.title} ({self.business.name})"


class KnowledgeDocument(models.Model):
    """
    Metadata and extracted content for uploaded files (PDF, DOCX, TXT, CSV, XLSX).
    """

    class FileType(models.TextChoices):
        PDF = 'pdf', _('PDF Document')
        DOCX = 'docx', _('Word Document (DOCX)')
        TXT = 'txt', _('Plain Text')
        CSV = 'csv', _('CSV Spreadsheet')
        XLSX = 'xlsx', _('Excel Spreadsheet')
        OTHER = 'other', _('Other Document')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_documents',
        verbose_name=_('business'),
    )
    source = models.OneToOneField(
        KnowledgeSource,
        on_delete=models.CASCADE,
        related_name='document',
        verbose_name=_('knowledge source'),
    )
    file = models.FileField(upload_to=knowledge_document_path, max_length=500)
    original_filename = models.CharField(_('original filename'), max_length=255)
    file_type = models.CharField(_('file type'), max_length=10, choices=FileType.choices)
    mime_type = models.CharField(_('MIME type'), max_length=100, blank=True)
    file_size_bytes = models.PositiveIntegerField(_('file size (bytes)'), default=0)
    file_hash = models.CharField(_('SHA-256 hash'), max_length=64, blank=True, db_index=True)
    extracted_text = models.TextField(_('extracted text'), blank=True)
    page_count = models.PositiveIntegerField(_('page count'), default=1)
    character_count = models.PositiveIntegerField(_('character count'), default=0)
    token_count = models.PositiveIntegerField(_('token count'), default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def chunk_count(self) -> int:
        return self.chunks.count()

    @chunk_count.setter
    def chunk_count(self, val: int):
        pass

    class Meta:
        verbose_name = _('knowledge document')
        verbose_name_plural = _('knowledge documents')

    def __str__(self) -> str:
        return f"{self.original_filename} ({self.file_size_bytes // 1024} KB)"


class KnowledgeItem(models.Model):
    """
    Structured domain knowledge records: FAQs, Products, Services, Policies, and Business Info.
    """

    class ItemType(models.TextChoices):
        BUSINESS_INFO = 'BUSINESS_INFO', _('Business Information')
        FAQ = 'FAQ', _('FAQ Item')
        PRODUCT = 'PRODUCT', _('Product Item')
        SERVICE = 'SERVICE', _('Service Item')
        POLICY = 'POLICY', _('Policy Item')

    class ProductAvailability(models.TextChoices):
        IN_STOCK = 'IN_STOCK', _('In Stock')
        OUT_OF_STOCK = 'OUT_OF_STOCK', _('Out of Stock')
        PREORDER = 'PREORDER', _('Available for Pre-Order')
        DISCONTINUED = 'DISCONTINUED', _('Discontinued')

    StockStatus = ProductAvailability

    class PolicyType(models.TextChoices):
        DELIVERY = 'DELIVERY', _('Delivery & Shipping Policy')
        RETURN = 'RETURN', _('Return Policy')
        REFUND = 'REFUND', _('Refund Policy')
        CANCELLATION = 'CANCELLATION', _('Order Cancellation Policy')
        PAYMENT = 'PAYMENT', _('Payment Policy & Methods')
        PRIVACY = 'PRIVACY', _('Privacy Policy')
        WARRANTY = 'WARRANTY', _('Warranty Policy')
        TERMS = 'TERMS', _('Terms and Conditions')
        CUSTOM = 'CUSTOM', _('Custom Policy')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_items',
        verbose_name=_('business'),
    )
    source = models.ForeignKey(
        KnowledgeSource,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name=_('knowledge source'),
    )
    item_type = models.CharField(
        _('item type'),
        max_length=20,
        choices=ItemType.choices,
        db_index=True,
    )
    # FAQ specific fields
    question = models.TextField(_('question'), blank=True)
    answer = models.TextField(_('answer'), blank=True)

    # Product specific fields
    sku = models.CharField(_('SKU'), max_length=100, blank=True)
    price = models.DecimalField(_('price'), max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(_('currency'), max_length=10, default='BDT')
    availability_status = models.CharField(
        _('availability status'),
        max_length=20,
        choices=ProductAvailability.choices,
        default=ProductAvailability.IN_STOCK,
        blank=True,
    )
    product_url = models.URLField(_('product URL'), max_length=500, blank=True)
    image_url = models.URLField(_('image URL'), max_length=500, blank=True)
    variants = models.JSONField(_('variants'), default=list, blank=True)

    # Service specific fields
    duration_minutes = models.PositiveIntegerField(_('duration (minutes)'), null=True, blank=True)
    service_terms = models.TextField(_('service terms'), blank=True)

    # Policy specific fields
    policy_type = models.CharField(
        _('policy type'),
        max_length=30,
        choices=PolicyType.choices,
        blank=True,
    )
    effective_date = models.DateField(_('effective date'), null=True, blank=True)
    expiry_date = models.DateField(_('expiry date'), null=True, blank=True)

    # General / structured payload
    content = models.TextField(_('searchable content'), blank=True)
    additional_data = models.JSONField(_('additional data'), default=dict, blank=True)
    is_active = models.BooleanField(_('is active'), default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def chunk_count(self) -> int:
        return self.chunks.count()

    @chunk_count.setter
    def chunk_count(self, val: int):
        pass

    class Meta:
        verbose_name = _('knowledge item')
        verbose_name_plural = _('knowledge items')
        indexes = [
            models.Index(fields=['business', 'item_type', 'is_active']),
            models.Index(fields=['business', 'sku']),
        ]

    def __str__(self) -> str:
        if self.item_type == self.ItemType.FAQ:
            return f"FAQ: {self.question[:60]}"
        elif self.item_type == self.ItemType.PRODUCT:
            return f"Product: {self.source.title} (SKU: {self.sku})"
        elif self.item_type == self.ItemType.POLICY:
            return f"Policy: {self.get_policy_type_display()}"
        return f"Item: {self.source.title}"

    @property
    def name(self) -> str:
        return self.source.title if self.source else (self.question or '')

    @name.setter
    def name(self, val: str) -> None:
        try:
            if self.source:
                self.source.title = val
        except Exception:
            # source not yet assigned (e.g. during form.save(commit=False))
            pass

    @property
    def description(self) -> str:
        return self.content

    @description.setter
    def description(self, val: str) -> None:
        self.content = val

    @property
    def stock_status(self) -> str:
        return self.availability_status

    @stock_status.setter
    def stock_status(self, val: str) -> None:
        self.availability_status = val

    @property
    def url(self) -> str:
        return self.product_url

    @url.setter
    def url(self, val: str) -> None:
        self.product_url = val

    @property
    def terms(self) -> str:
        return self.service_terms

    @terms.setter
    def terms(self, val: str) -> None:
        self.service_terms = val

    @property
    def category(self) -> str:
        if self.additional_data and isinstance(self.additional_data, dict):
            return self.additional_data.get('category', '')
        return ''

    @category.setter
    def category(self, val: str) -> None:
        if self.additional_data is None or not isinstance(self.additional_data, dict):
            self.additional_data = {}
        self.additional_data['category'] = val

    def to_rag_text(self) -> str:
        """Serializes the item into clean text representation for chunking and RAG retrieval."""
        parts = []
        if self.item_type == self.ItemType.FAQ:
            parts.append(f"Question: {self.question}")
            parts.append(f"Answer: {self.answer}")
        elif self.item_type == self.ItemType.PRODUCT:
            parts.append(f"Product: {self.source.title}")
            if self.sku:
                parts.append(f"SKU: {self.sku}")
            if self.price is not None:
                parts.append(f"Price: {self.price} {self.currency}")
            parts.append(f"Availability: {self.get_availability_status_display()}")
            if self.content:
                parts.append(f"Description: {self.content}")
            if self.variants:
                parts.append(f"Variants: {', '.join(str(v) for v in self.variants)}")
        elif self.item_type == self.ItemType.SERVICE:
            parts.append(f"Service: {self.source.title}")
            if self.price is not None:
                parts.append(f"Price: {self.price} {self.currency}")
            if self.duration_minutes:
                parts.append(f"Duration: {self.duration_minutes} minutes")
            if self.content:
                parts.append(f"Description: {self.content}")
            if self.service_terms:
                parts.append(f"Terms: {self.service_terms}")
        elif self.item_type == self.ItemType.POLICY:
            parts.append(f"Policy: {self.source.title} ({self.get_policy_type_display()})")
            if self.effective_date:
                parts.append(f"Effective Date: {self.effective_date}")
            if self.content:
                parts.append(self.content)
        else:
            parts.append(f"Title: {self.source.title}")
            if self.content:
                parts.append(self.content)
        return "\n".join(parts)


class KnowledgeChunk(models.Model):
    """
    Normalized, embedded text segment for vector similarity search.
    Vector embeddings are stored as a 1536-dimensional float vector.
    """
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_chunks',
        verbose_name=_('business'),
    )
    source = models.ForeignKey(
        KnowledgeSource,
        on_delete=models.CASCADE,
        related_name='chunks',
        verbose_name=_('knowledge source'),
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='chunks',
        verbose_name=_('document'),
    )
    item = models.ForeignKey(
        'KnowledgeItem',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='chunks',
        verbose_name=_('knowledge item'),
    )
    chunk_index = models.PositiveIntegerField(_('chunk index'), default=0)
    content = models.TextField(_('chunk text content'))
    content_hash = models.CharField(_('content hash'), max_length=64, db_index=True)
    token_count = models.PositiveIntegerField(_('token count'), default=0)
    # Stored vector: 1536 float elements (compatible with text-embedding-3-small)
    embedding_vector = models.JSONField(
        _('embedding vector'),
        default=list,
        help_text=_('1536-dimensional normalized vector embedding'),
    )
    embedding_model = models.CharField(_('embedding model'), max_length=100, default='text-embedding-3-small')
    page_number = models.PositiveIntegerField(_('page number'), null=True, blank=True)
    section_heading = models.CharField(_('section heading'), max_length=255, blank=True)
    source_title = models.CharField(_('source title'), max_length=255, blank=True)
    source_type = models.CharField(_('source type'), max_length=30, blank=True, db_index=True)
    language = models.CharField(_('language'), max_length=10, default='en')
    is_active = models.BooleanField(_('is active'), default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('knowledge chunk')
        verbose_name_plural = _('knowledge chunks')
        ordering = ['chunk_index']
        indexes = [
            models.Index(fields=['business', 'is_active']),
            models.Index(fields=['business', 'source_type', 'is_active']),
            models.Index(fields=['content_hash']),
        ]

    def __str__(self) -> str:
        return f"Chunk #{self.chunk_index} of {self.source_title} ({self.token_count} toks)"

    @property
    def heading(self) -> str:
        return self.section_heading

    @heading.setter
    def heading(self, val: str):
        self.section_heading = val


class KnowledgeIndexingJob(models.Model):
    """
    Audit log of document and source indexing background operations.
    """

    class JobType(models.TextChoices):
        DOCUMENT_INGEST = 'DOCUMENT_INGEST', _('Document Ingestion')
        REINDEX = 'REINDEX', _('Source Re-indexing')
        WEBSITE_CRAWL = 'WEBSITE_CRAWL', _('Website Crawl')
        BULK_IMPORT = 'BULK_IMPORT', _('Bulk CSV Import')

    class Status(models.TextChoices):
        QUEUED = 'QUEUED', _('Queued')
        PROCESSING = 'PROCESSING', _('Processing')
        COMPLETED = 'COMPLETED', _('Completed')
        FAILED = 'FAILED', _('Failed')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_indexing_jobs',
        verbose_name=_('business'),
    )
    source = models.ForeignKey(
        KnowledgeSource,
        on_delete=models.CASCADE,
        related_name='indexing_jobs',
        null=True,
        blank=True,
    )
    job_type = models.CharField(_('job type'), max_length=30, choices=JobType.choices)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.QUEUED, db_index=True)
    chunks_created = models.PositiveIntegerField(_('chunks created'), default=0)
    tokens_used = models.PositiveIntegerField(_('tokens used'), default=0)
    cost_usd = models.DecimalField(_('cost (USD)'), max_digits=10, decimal_places=6, default=Decimal('0.000000'))
    error_message = models.TextField(_('error message'), blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('indexing job')
        verbose_name_plural = _('indexing jobs')
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f"Job #{self.pk} ({self.job_type}, {self.status})"

    @property
    def duration_seconds(self) -> float:
        if self.started_at and self.completed_at:
            return round((self.completed_at - self.started_at).total_seconds(), 2)
        return 0.0

    @duration_seconds.setter
    def duration_seconds(self, val: float):
        pass

    @property
    def job_id(self) -> str:
        return f"job-{self.pk}"

    @job_id.setter
    def job_id(self, val: str):
        pass


class KnowledgeSearchLog(models.Model):
    """
    Audit and telemetry record for customer RAG search queries.
    Captures query text, top similarity score, latency, and whether information was found.
    """
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_search_logs',
        verbose_name=_('business'),
    )
    query_text = models.TextField(_('query text'))
    chunks_retrieved_count = models.PositiveIntegerField(_('chunks retrieved'), default=0)
    top_score = models.FloatField(_('top similarity score'), default=0.0)
    has_relevant_result = models.BooleanField(_('has relevant result'), default=False)
    sources_cited = models.JSONField(_('sources cited'), default=list, blank=True)
    latency_ms = models.PositiveIntegerField(_('latency (ms)'), default=0)
    is_test_query = models.BooleanField(_('is test query'), default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _('knowledge search log')
        verbose_name_plural = _('knowledge search logs')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'created_at']),
            models.Index(fields=['business', 'has_relevant_result']),
        ]

    def __str__(self) -> str:
        return f"RAGSearch({self.business.name}, score={self.top_score:.2f}, found={self.has_relevant_result})"

    @property
    def chunks_retrieved(self) -> int:
        return self.chunks_retrieved_count

    @chunks_retrieved.setter
    def chunks_retrieved(self, val: int) -> None:
        self.chunks_retrieved_count = val

    @property
    def top_similarity_score(self) -> float:
        return self.top_score

    @top_similarity_score.setter
    def top_similarity_score(self, val: float) -> None:
        self.top_score = val

    @property
    def execution_time_ms(self) -> int:
        return self.latency_ms

    @execution_time_ms.setter
    def execution_time_ms(self, val: int) -> None:
        self.latency_ms = val

    @property
    def source_citations(self) -> list:
        return self.sources_cited

    @source_citations.setter
    def source_citations(self, val: list) -> None:
        self.sources_cited = val


class KnowledgeSettings(models.Model):
    """
    Per-business configuration for the Knowledge Base & RAG retrieval engine.
    """
    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='knowledge_settings',
        verbose_name=_('business'),
    )
    chunk_size = models.PositiveIntegerField(
        _('chunk size (approx tokens)'),
        default=800,
        help_text=_('Target chunk size for document splitting.'),
    )
    chunk_overlap = models.PositiveIntegerField(
        _('chunk overlap (tokens)'),
        default=120,
        help_text=_('Token overlap between consecutive chunks to preserve context.'),
    )
    relevance_threshold = models.FloatField(
        _('relevance similarity threshold'),
        default=0.65,
        help_text=_('Minimum cosine similarity required to inject a chunk into AI context (0.0 to 1.0).'),
    )
    top_k_chunks = models.PositiveIntegerField(
        _('top-k retrieved chunks'),
        default=4,
        help_text=_('Maximum number of relevant chunks passed to the LLM response generator.'),
    )
    embedding_model = models.CharField(
        _('embedding model'),
        max_length=100,
        default='text-embedding-3-small',
    )
    max_upload_size_mb = models.PositiveIntegerField(
        _('max upload size (MB)'),
        default=20,
        help_text=_('Maximum allowed individual document upload size in megabytes.'),
    )
    auto_indexing_enabled = models.BooleanField(
        _('auto indexing enabled'),
        default=True,
        help_text=_('Automatically index sources upon creation or update.'),
    )
    citation_display_enabled = models.BooleanField(
        _('citation display enabled'),
        default=True,
        help_text=_('Show source citations to human agents in Unified Inbox suggestion panel.'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def chunk_count(self) -> int:
        return self.chunks.count()

    @chunk_count.setter
    def chunk_count(self, val: int):
        pass

    class Meta:
        verbose_name = _('knowledge settings')
        verbose_name_plural = _('knowledge settings')

    def __str__(self) -> str:
        return f"KnowledgeSettings for {self.business.name}"

    @classmethod
    def get_for_business(cls, business) -> KnowledgeSettings:
        settings_obj, _ = cls.objects.get_or_create(business=business)
        return settings_obj
