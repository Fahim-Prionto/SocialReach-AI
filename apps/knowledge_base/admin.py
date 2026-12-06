from django.contrib import admin
from apps.knowledge_base.models import (
    KnowledgeSource,
    KnowledgeDocument,
    KnowledgeItem,
    KnowledgeChunk,
    KnowledgeIndexingJob,
    KnowledgeSearchLog,
    KnowledgeSettings,
)


@admin.register(KnowledgeSource)
class KnowledgeSourceAdmin(admin.ModelAdmin):
    list_display = ('title', 'business', 'source_type', 'status', 'is_active', 'indexed_at', 'created_at')
    list_filter = ('source_type', 'status', 'is_active', 'language')
    search_fields = ('title', 'business__name', 'category', 'description')
    readonly_fields = ('created_at', 'updated_at', 'indexed_at')


@admin.register(KnowledgeDocument)
class KnowledgeDocumentAdmin(admin.ModelAdmin):
    list_display = ('original_filename', 'business', 'source', 'file_type', 'file_size_bytes', 'character_count', 'token_count', 'created_at')
    list_filter = ('file_type',)
    search_fields = ('original_filename', 'business__name', 'file_hash')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(KnowledgeItem)
class KnowledgeItemAdmin(admin.ModelAdmin):
    list_display = ('item_type', 'business', 'source', 'question', 'sku', 'price', 'is_active', 'created_at')
    list_filter = ('item_type', 'is_active')
    search_fields = ('question', 'answer', 'sku', 'business__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(KnowledgeChunk)
class KnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'source', 'chunk_index', 'token_count', 'page_number', 'is_active', 'created_at')
    list_filter = ('is_active', 'language')
    search_fields = ('source_title', 'content', 'business__name')
    readonly_fields = ('created_at',)


@admin.register(KnowledgeIndexingJob)
class KnowledgeIndexingJobAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'source', 'job_type', 'status', 'chunks_created', 'tokens_used', 'cost_usd', 'created_at')
    list_filter = ('job_type', 'status')
    search_fields = ('business__name', 'error_message')
    readonly_fields = ('created_at', 'started_at', 'completed_at')


@admin.register(KnowledgeSearchLog)
class KnowledgeSearchLogAdmin(admin.ModelAdmin):
    list_display = ('query_text', 'business', 'chunks_retrieved_count', 'top_score', 'has_relevant_result', 'latency_ms', 'created_at')
    list_filter = ('has_relevant_result', 'is_test_query')
    search_fields = ('query_text', 'business__name')
    readonly_fields = ('created_at',)


@admin.register(KnowledgeSettings)
class KnowledgeSettingsAdmin(admin.ModelAdmin):
    list_display = ('business', 'chunk_size', 'chunk_overlap', 'relevance_threshold', 'top_k_chunks', 'auto_indexing_enabled', 'citation_display_enabled')
    list_filter = ('auto_indexing_enabled', 'citation_display_enabled')
    search_fields = ('business__name',)
    readonly_fields = ('created_at', 'updated_at')
