"""
Knowledge Base Subscription and Resource Limits Enforcer.
Enforces tenant quotas on knowledge sources, documents, website imports,
total vector chunks, and upload file sizes.
"""
from __future__ import annotations

import logging
from typing import Dict, Optional, Tuple

from django.conf import settings
from apps.knowledge_base.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeSettings,
    KnowledgeSource,
)

logger = logging.getLogger(__name__)


class KnowledgeLimitService:
    """
    Evaluates business subscription limits and prevents resource exhaustion or abuse.
    """
    DEFAULT_MAX_SOURCES = 50
    DEFAULT_MAX_DOCUMENTS = 25
    DEFAULT_MAX_WEBSITE_IMPORTS = 5
    DEFAULT_MAX_TOTAL_CHUNKS = 5000
    DEFAULT_MAX_FILE_SIZE_MB = 20

    @classmethod
    def get_limits(cls, business) -> Dict[str, int]:
        """
        Retrieves configured or plan-specific limits for the tenant.
        """
        kb_settings = KnowledgeSettings.get_for_business(business)
        max_file_size = getattr(kb_settings, 'max_upload_size_mb', cls.DEFAULT_MAX_FILE_SIZE_MB) or cls.DEFAULT_MAX_FILE_SIZE_MB

        return {
            'max_sources': getattr(settings, 'KB_MAX_SOURCES_PER_BUSINESS', cls.DEFAULT_MAX_SOURCES),
            'max_documents': getattr(settings, 'KB_MAX_DOCUMENTS_PER_BUSINESS', cls.DEFAULT_MAX_DOCUMENTS),
            'max_websites': getattr(settings, 'KB_MAX_WEBSITES_PER_BUSINESS', cls.DEFAULT_MAX_WEBSITE_IMPORTS),
            'max_chunks': getattr(settings, 'KB_MAX_CHUNKS_PER_BUSINESS', cls.DEFAULT_MAX_TOTAL_CHUNKS),
            'max_file_size_mb': max_file_size,
        }

    @classmethod
    def get_usage(cls, business) -> Dict[str, int]:
        """
        Returns current resource usage metrics for the tenant.
        """
        return {
            'sources_count': KnowledgeSource.objects.filter(business=business).count(),
            'documents_count': KnowledgeDocument.objects.filter(business=business).count(),
            'websites_count': KnowledgeSource.objects.filter(
                business=business, source_type=KnowledgeSource.SourceType.WEBSITE
            ).count(),
            'chunks_count': KnowledgeChunk.objects.filter(business=business).count(),
        }

    @classmethod
    def can_add_source(cls, business, source_type: Optional[str] = None) -> Tuple[bool, str]:
        """
        Checks whether the business can add another knowledge source.
        """
        limits = cls.get_limits(business)
        usage = cls.get_usage(business)

        if usage['sources_count'] >= limits['max_sources']:
            return False, f"Maximum source limit ({limits['max_sources']}) reached for your plan."

        if source_type == KnowledgeSource.SourceType.WEBSITE:
            if usage['websites_count'] >= limits['max_websites']:
                return False, f"Maximum website import limit ({limits['max_websites']}) reached for your plan."

        return True, ""

    @classmethod
    def can_upload_document(cls, business, file_size_bytes: int) -> Tuple[bool, str]:
        """
        Checks document count quota and file size limits.
        """
        limits = cls.get_limits(business)
        usage = cls.get_usage(business)

        if usage['documents_count'] >= limits['max_documents']:
            return False, f"Maximum document limit ({limits['max_documents']}) reached for your plan."

        max_bytes = limits['max_file_size_mb'] * 1024 * 1024
        if file_size_bytes > max_bytes:
            return False, f"File size exceeds maximum allowed limit of {limits['max_file_size_mb']}MB."

        return True, ""

    @classmethod
    def can_import_website(cls, business) -> Tuple[bool, str]:
        """
        Checks website import count quota.
        """
        return cls.can_add_source(business, source_type=KnowledgeSource.SourceType.WEBSITE)

    @classmethod
    def can_add_chunks(cls, business, additional_chunks: int = 1) -> Tuple[bool, str]:
        """
        Checks vector chunk quota to prevent uncontrolled database growth.
        """
        limits = cls.get_limits(business)
        current_chunks = KnowledgeChunk.objects.filter(business=business).count()

        if current_chunks + additional_chunks > limits['max_chunks']:
            return False, f"Vector chunk limit ({limits['max_chunks']}) exceeded for your plan."

        return True, ""
