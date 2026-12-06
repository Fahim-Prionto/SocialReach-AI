"""
Celery Background Tasks for SocialReach AI Knowledge Base.
Handles asynchronous document text extraction, chunking, embedding generation,
website crawling, and re-indexing jobs.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.knowledge_base.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeIndexingJob,
    KnowledgeItem,
    KnowledgeSettings,
    KnowledgeSource,
)
from apps.knowledge_base.services.chunker import TextChunker
from apps.knowledge_base.services.embedding_service import EmbeddingService
from apps.knowledge_base.services.text_extractor import TextExtractor
from apps.knowledge_base.services.website_importer import WebsiteImporter

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=10)
def index_document_task(self, document_id: int) -> bool:
    """
    Celery task to parse an uploaded document, chunk its text, generate embeddings,
    and index chunks into the vector store.
    """
    start_time = time.perf_counter()
    try:
        doc = KnowledgeDocument.objects.select_related('source', 'business').get(pk=document_id)
        source = doc.source
        business = doc.business
    except KnowledgeDocument.DoesNotExist:
        logger.error("KnowledgeDocument #%d not found.", document_id)
        return False

    # Create or update indexing job
    job = KnowledgeIndexingJob.objects.create(
        business=business,
        source=source,
        job_type=KnowledgeIndexingJob.JobType.DOCUMENT_INGEST,
        status=KnowledgeIndexingJob.Status.PROCESSING,
        started_at=timezone.now(),
    )

    source.status = KnowledgeSource.Status.PROCESSING
    source.save(update_fields=['status', 'updated_at'])

    try:
        # 1. Text Extraction
        file_path = doc.file.path
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File at {file_path} does not exist.")

        extracted_units = TextExtractor.extract_from_file(file_path, doc.original_filename)
        combined_text = "\n\n".join(u['text'] for u in extracted_units)
        page_count = max([u['page'] for u in extracted_units if u['page']] or [1])

        doc.extracted_text = combined_text
        doc.page_count = page_count
        doc.token_count = EmbeddingService.count_tokens(combined_text)
        doc.save(update_fields=['extracted_text', 'page_count', 'token_count'])

        # 2. Semantic Chunking
        kb_settings = KnowledgeSettings.get_for_business(business)
        chunker = TextChunker(
            chunk_size_tokens=kb_settings.chunk_size,
            overlap_tokens=kb_settings.chunk_overlap,
        )
        chunks_data = chunker.chunk_extracted_units(extracted_units)

        if not chunks_data:
            raise ValueError("No valid chunks could be created from document text.")

        # 3. Vector Embeddings
        embedding_svc = EmbeddingService(business=business)
        texts_to_embed = [c['content'] for c in chunks_data]
        embeddings_res = embedding_svc.get_embeddings_batch(texts_to_embed)

        total_tokens = sum(r[1] for r in embeddings_res)
        total_cost = sum(r[2] for r in embeddings_res)

        with transaction.atomic():
            # Atomic swap: Delete old chunks for this document and insert new ones
            KnowledgeChunk.objects.filter(document=doc).delete()

            chunks_to_create = []
            for c_data, (vec, tok, _) in zip(chunks_data, embeddings_res):
                chunk = KnowledgeChunk(
                    business=business,
                    source=source,
                    document=doc,
                    source_type=KnowledgeSource.SourceType.DOCUMENT,
                    chunk_index=c_data['chunk_index'],
                    content=c_data['content'],
                    content_hash=c_data['content_hash'],
                    embedding_vector=vec,
                    token_count=tok,
                    page_number=c_data.get('page_number'),
                    heading=c_data.get('heading') or "",
                    is_active=True,
                )
                chunks_to_create.append(chunk)

            KnowledgeChunk.objects.bulk_create(chunks_to_create)

            # Update document and source
            doc.chunk_count = len(chunks_to_create)
            doc.save(update_fields=['chunk_count'])

            source.status = KnowledgeSource.Status.INDEXED
            source.chunk_count = len(chunks_to_create)
            source.total_tokens = total_tokens
            source.indexed_at = timezone.now()
            source.error_message = ""
            source.save(update_fields=['status', 'indexed_at', 'metadata', 'error_message', 'updated_at'])

            # Complete job
            job.status = KnowledgeIndexingJob.Status.COMPLETED
            job.chunks_created = len(chunks_to_create)
            job.tokens_used = total_tokens
            job.cost_usd = total_cost
            job.completed_at = timezone.now()
            job.save(update_fields=['status', 'chunks_created', 'tokens_used', 'cost_usd', 'completed_at'])

        logger.info(
            "Document #%d indexed successfully: %d chunks, %d tokens in %.2fs",
            document_id, len(chunks_to_create), total_tokens, time.perf_counter() - start_time
        )
        return True

    except Exception as exc:
        logger.exception("Failed indexing document #%d: %s", document_id, exc)
        duration_s = time.perf_counter() - start_time
        err_msg = str(exc)[:500]

        source.status = KnowledgeSource.Status.FAILED
        source.error_message = err_msg
        source.save(update_fields=['status', 'error_message', 'updated_at'])

        job.status = KnowledgeIndexingJob.Status.FAILED
        job.error_message = err_msg
        job.completed_at = timezone.now()
        job.save(update_fields=['status', 'error_message', 'completed_at'])

        return False


@shared_task(bind=True, max_retries=2, default_retry_delay=10)
def index_website_task(self, source_id: int) -> bool:
    """
    Crawls website URL, extracts cleaned text, chunks, embeds, and updates source.
    """
    start_time = time.perf_counter()
    try:
        source = KnowledgeSource.objects.select_related('business').get(pk=source_id)
        business = source.business
    except KnowledgeSource.DoesNotExist:
        logger.error("KnowledgeSource #%d not found.", source_id)
        return False

    job = KnowledgeIndexingJob.objects.create(
        business=business,
        source=source,
        job_type=KnowledgeIndexingJob.JobType.WEBSITE_CRAWL,
        status=KnowledgeIndexingJob.Status.PROCESSING,
        started_at=timezone.now(),
    )

    source.status = KnowledgeSource.Status.PROCESSING
    source.save(update_fields=['status', 'updated_at'])

    try:
        web_data = WebsiteImporter.fetch_and_clean(source.website_url)
        clean_text = web_data['text']

        kb_settings = KnowledgeSettings.get_for_business(business)
        chunker = TextChunker(
            chunk_size_tokens=kb_settings.chunk_size,
            overlap_tokens=kb_settings.chunk_overlap,
        )
        chunks_data = chunker.chunk_text(clean_text, heading=web_data['title'])

        if not chunks_data:
            raise ValueError("No readable chunks extracted from website.")

        embedding_svc = EmbeddingService(business=business)
        texts_to_embed = [c['content'] for c in chunks_data]
        embeddings_res = embedding_svc.get_embeddings_batch(texts_to_embed)

        total_tokens = sum(r[1] for r in embeddings_res)
        total_cost = sum(r[2] for r in embeddings_res)

        with transaction.atomic():
            KnowledgeChunk.objects.filter(source=source).delete()

            chunks_to_create = []
            for c_data, (vec, tok, _) in zip(chunks_data, embeddings_res):
                chunk = KnowledgeChunk(
                    business=business,
                    source=source,
                    source_type=KnowledgeSource.SourceType.WEBSITE,
                    source_title=source.title,
                    chunk_index=c_data['chunk_index'],
                    content=c_data['content'],
                    content_hash=c_data['content_hash'],
                    embedding_vector=vec,
                    token_count=tok,
                    section_heading=c_data.get('heading') or "",
                    is_active=True,
                )
                chunks_to_create.append(chunk)

            KnowledgeChunk.objects.bulk_create(chunks_to_create)

            source.status = KnowledgeSource.Status.INDEXED
            source.chunk_count = len(chunks_to_create)
            source.total_tokens = total_tokens
            source.indexed_at = timezone.now()
            source.error_message = ""
            if not source.title or source.title == source.website_url:
                source.title = web_data['title'][:255]
            if not source.description and web_data.get('description'):
                source.description = web_data['description'][:500]
            source.save()

            job.status = KnowledgeIndexingJob.Status.COMPLETED
            job.chunks_created = len(chunks_to_create)
            job.tokens_used = total_tokens
            job.cost_usd = total_cost
            job.completed_at = timezone.now()
            job.save(update_fields=['status', 'chunks_created', 'tokens_used', 'cost_usd', 'completed_at'])

        logger.info("Website #%d indexed successfully: %d chunks in %.2fs", source_id, len(chunks_to_create), time.perf_counter() - start_time)
        return True

    except Exception as exc:
        logger.exception("Failed indexing website source #%d: %s", source_id, exc)
        err_msg = str(exc)[:500]

        source.status = KnowledgeSource.Status.FAILED
        source.error_message = err_msg
        source.save(update_fields=['status', 'error_message', 'updated_at'])

        job.status = KnowledgeIndexingJob.Status.FAILED
        job.error_message = err_msg
        job.completed_at = timezone.now()
        job.save(update_fields=['status', 'error_message', 'completed_at'])

        return False


@shared_task
def index_knowledge_item_task(item_id: int) -> bool:
    """
    Indexes an individual structured KnowledgeItem (FAQ, Product, Service, Policy).
    Formats item into search-optimized text, chunks, embeds, and creates KnowledgeChunk.
    """
    try:
        item = KnowledgeItem.objects.select_related('source', 'business').get(pk=item_id)
        source = item.source
        business = item.business
    except KnowledgeItem.DoesNotExist:
        logger.error("KnowledgeItem #%d does not exist.", item_id)
        return False

    try:
        # Build contextual text representation
        text = item.to_rag_text()
        heading = item.name or str(item)

        # Chunk and embed
        chunker = TextChunker()
        chunks_data = chunker.chunk_text(text, heading=heading)
        embedding_svc = EmbeddingService(business=business)
        embeddings_res = embedding_svc.get_embeddings_batch([c['content'] for c in chunks_data])

        with transaction.atomic():
            # Delete only chunks associated with this specific item
            KnowledgeChunk.objects.filter(item=item).delete()

            chunks_to_create = []
            for c_data, (vec, tok, _) in zip(chunks_data, embeddings_res):
                chunk = KnowledgeChunk(
                    business=business,
                    source=source,
                    item=item,
                    source_type=source.source_type,
                    source_title=source.title,
                    chunk_index=c_data['chunk_index'],
                    content=c_data['content'],
                    content_hash=c_data['content_hash'],
                    embedding_vector=vec,
                    token_count=tok,
                    section_heading=heading,
                    is_active=item.is_active,
                )
                chunks_to_create.append(chunk)

            KnowledgeChunk.objects.bulk_create(chunks_to_create)

            # Update source stats reflecting all items
            source.chunk_count = KnowledgeChunk.objects.filter(source=source).count()
            source.status = KnowledgeSource.Status.INDEXED
            source.indexed_at = timezone.now()
            source.save(update_fields=['status', 'indexed_at', 'metadata', 'updated_at'])

        return True

    except Exception as exc:
        logger.exception("Failed indexing knowledge item #%d: %s", item_id, exc)
        return False
