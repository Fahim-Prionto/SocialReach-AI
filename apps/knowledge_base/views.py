"""
Views for SocialReach AI Knowledge Base & RAG Engine.
Provides comprehensive multi-tenant management for business info, FAQs, products,
services, policies, documents, website crawlers, RAG simulation, settings, and indexing history.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
from typing import Optional

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership
from apps.knowledge_base.forms import (
    CSVImportForm,
    DocumentUploadForm,
    FAQForm,
    KnowledgeSettingsForm,
    KnowledgeTestingForm,
    PolicyForm,
    ProductForm,
    ServiceForm,
    WebsiteSourceForm,
)
from apps.knowledge_base.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeIndexingJob,
    KnowledgeItem,
    KnowledgeSearchLog,
    KnowledgeSettings,
    KnowledgeSource,
)
from apps.knowledge_base.services.grounding_evaluator import GroundingEvaluator
from apps.knowledge_base.services.limit_enforcer import KnowledgeLimitService
from apps.knowledge_base.services.rag_engine import RAGEngine
from apps.knowledge_base.services.website_importer import WebsiteImporter, WebsiteImportError
from apps.knowledge_base.tasks import (
    index_document_task,
    index_knowledge_item_task,
    index_website_task,
)

logger = logging.getLogger(__name__)


def _is_admin(user, business) -> bool:
    """Helper to verify if user has administrative rights for business."""
    if not user.is_authenticated:
        return False
    if user.is_staff or business.owner_id == user.pk:
        return True
    membership = BusinessMembership.objects.filter(
        user=user,
        business=business,
        status=BusinessMembership.Status.ACTIVE,
    ).first()
    return bool(membership and membership.role == BusinessMembership.Role.BUSINESS_ADMIN)


# ── 1. Knowledge Base Dashboard Overview ──────────────────────────────────────────

@login_required
@business_access_required
def kb_dashboard_view(request: HttpRequest) -> HttpResponse:
    """Main Knowledge Base overview dashboard with live database metrics."""
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    # Calculate real database metrics
    total_sources = KnowledgeSource.objects.filter(business=business).count()
    active_sources = KnowledgeSource.objects.filter(business=business, is_active=True).count()
    uploaded_docs = KnowledgeDocument.objects.filter(business=business).count()
    total_chunks = KnowledgeChunk.objects.filter(business=business, is_active=True).count()
    processing_docs = KnowledgeSource.objects.filter(
        business=business, status__in=[KnowledgeSource.Status.QUEUED, KnowledgeSource.Status.PROCESSING]
    ).count()
    failed_docs = KnowledgeSource.objects.filter(business=business, status=KnowledgeSource.Status.FAILED).count()

    last_source = (
        KnowledgeSource.objects.filter(business=business, indexed_at__isnull=False)
        .order_by('-indexed_at')
        .first()
    )
    last_indexed_time = last_source.last_indexed_at if last_source else None

    # Storage usage
    storage_bytes = (
        KnowledgeDocument.objects.filter(business=business).aggregate(total=Sum('file_size_bytes'))['total'] or 0
    )
    storage_mb = round(storage_bytes / (1024 * 1024), 2)

    # Search activity
    search_activity_count = KnowledgeSearchLog.objects.filter(business=business).count()

    # Category counts
    faq_count = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.FAQ).count()
    product_count = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.PRODUCT).count()
    service_count = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.SERVICE).count()
    policy_count = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.POLICY).count()
    website_count = KnowledgeSource.objects.filter(business=business, source_type=KnowledgeSource.SourceType.WEBSITE).count()

    limit_usage = KnowledgeLimitService.get_usage(business)
    limits = KnowledgeLimitService.get_limits(business)

    # Recent sources
    recent_sources = KnowledgeSource.objects.filter(business=business).order_by('-updated_at')[:6]

    # Recent searches
    recent_searches = KnowledgeSearchLog.objects.filter(business=business).order_by('-created_at')[:5]

    context = {
        'total_sources': total_sources,
        'active_sources': active_sources,
        'uploaded_docs': uploaded_docs,
        'total_chunks': total_chunks,
        'processing_docs': processing_docs,
        'failed_docs': failed_docs,
        'last_indexed_time': last_indexed_time,
        'storage_mb': storage_mb,
        'search_activity_count': search_activity_count,
        'faq_count': faq_count,
        'product_count': product_count,
        'service_count': service_count,
        'policy_count': policy_count,
        'website_count': website_count,
        'recent_sources': recent_sources,
        'recent_searches': recent_searches,
        'limit_usage': limit_usage,
        'limits': limits,
        'is_admin': _is_admin(request.user, business),
    }
    return render(request, 'knowledge_base/dashboard.html', context)


# ── 2. All Sources List & Source Actions ──────────────────────────────────────────

@login_required
@business_access_required
def kb_sources_list_view(request: HttpRequest) -> HttpResponse:
    """Lists all sources with filtering and search."""
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    source_type = request.GET.get('type')
    status_filter = request.GET.get('status')
    search_q = request.GET.get('q', '').strip()

    qs = KnowledgeSource.objects.filter(business=business).order_by('-updated_at')

    if source_type:
        qs = qs.filter(source_type=source_type)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if search_q:
        qs = qs.filter(Q(title__icontains=search_q) | Q(description__icontains=search_q))

    paginator = Paginator(qs, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'knowledge_base/sources_list.html', {
        'page_obj': page_obj,
        'source_type': source_type,
        'status_filter': status_filter,
        'search_q': search_q,
        'source_types': KnowledgeSource.SourceType.choices,
        'statuses': KnowledgeSource.Status.choices,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
@require_POST
def kb_source_delete_view(request: HttpRequest, source_id: int) -> HttpResponse:
    """Deletes a knowledge source and all associated chunks."""
    business = get_current_business(request)
    source = get_object_or_404(KnowledgeSource, pk=source_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_sources_list')

    title = source.title
    source.delete()
    messages.success(request, f"Knowledge source '{title}' and all indexed chunks were deleted.")
    return redirect(request.META.get('HTTP_REFERER') or 'kb_sources_list')


@login_required
@business_access_required
@require_POST
def kb_source_reindex_view(request: HttpRequest, source_id: int) -> HttpResponse:
    """Triggers background re-indexing for a source."""
    business = get_current_business(request)
    source = get_object_or_404(KnowledgeSource, pk=source_id, business=business)

    if source.source_type == KnowledgeSource.SourceType.DOCUMENT:
        doc = getattr(source, 'document', None)
        if doc:
            index_document_task.delay(doc.id)
            messages.success(request, f"Re-indexing queued for document '{source.title}'.")
        else:
            messages.error(request, "No document attached to this source.")
    elif source.source_type == KnowledgeSource.SourceType.WEBSITE:
        index_website_task.delay(source.id)
        messages.success(request, f"Crawling and re-indexing queued for '{source.title}'.")
    else:
        # Reindex structured items under this source
        for item in source.items.all():
            index_knowledge_item_task.delay(item.id)
        messages.success(request, f"Re-indexing queued for items in '{source.title}'.")

    return redirect(request.META.get('HTTP_REFERER') or 'kb_sources_list')


# ── 3. Frequently Asked Questions (FAQs) ─────────────────────────────────────────

@login_required
@business_access_required
def kb_faqs_view(request: HttpRequest) -> HttpResponse:
    """Lists FAQs with search, category filtering, and export/import."""
    business = get_current_business(request)
    category = request.GET.get('category')
    search_q = request.GET.get('q', '').strip()

    qs = KnowledgeItem.objects.filter(
        business=business, item_type=KnowledgeItem.ItemType.FAQ
    ).order_by('-updated_at')

    if category:
        qs = qs.filter(category=category)
    if search_q:
        qs = qs.filter(Q(question__icontains=search_q) | Q(answer__icontains=search_q))

    categories = (
        KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.FAQ)
        .values_list('category', flat=True)
        .distinct()
    )

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'knowledge_base/faqs.html', {
        'page_obj': page_obj,
        'categories': [c for c in categories if c],
        'selected_category': category,
        'search_q': search_q,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_faq_create_view(request: HttpRequest) -> HttpResponse:
    """Creates a new FAQ and indexes it."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_faqs')

    if request.method == 'POST':
        form = FAQForm(request.POST)
        if form.is_valid():
            faq = form.save(commit=False)
            faq.business = business
            faq.item_type = KnowledgeItem.ItemType.FAQ

            # Create/get parent FAQ source BEFORE assigning to item (name setter needs source)
            source, _ = KnowledgeSource.objects.get_or_create(
                business=business,
                source_type=KnowledgeSource.SourceType.FAQ,
                defaults={'title': f"{business.name} FAQs", 'status': KnowledgeSource.Status.INDEXED},
            )
            faq.source = source
            faq.save()

            # Index item immediately / async
            index_knowledge_item_task(faq.id)

            messages.success(request, "FAQ created and indexed successfully.")
            return redirect('kb_faqs')
    else:
        form = FAQForm()

    return render(request, 'knowledge_base/faq_form.html', {'form': form, 'is_edit': False})


@login_required
@business_access_required
def kb_faq_edit_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Edits an existing FAQ."""
    business = get_current_business(request)
    faq = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.FAQ)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_faqs')

    if request.method == 'POST':
        form = FAQForm(request.POST, instance=faq)
        if form.is_valid():
            faq = form.save(commit=False)
            faq.name = faq.question[:255]
            faq.save()
            index_knowledge_item_task(faq.id)
            messages.success(request, "FAQ updated and re-indexed.")
            return redirect('kb_faqs')
    else:
        form = FAQForm(instance=faq)

    return render(request, 'knowledge_base/faq_form.html', {'form': form, 'is_edit': True, 'faq': faq})


@login_required
@business_access_required
@require_POST
def kb_faq_delete_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Deletes an FAQ and associated chunks."""
    business = get_current_business(request)
    faq = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.FAQ)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_faqs')

    src = faq.source
    KnowledgeChunk.objects.filter(item=faq).delete()
    faq.delete()
    if src:
        src.chunk_count = KnowledgeChunk.objects.filter(source=src).count()
        src.save(update_fields=['metadata', 'updated_at'])
    messages.success(request, "FAQ deleted.")
    return redirect('kb_faqs')


@login_required
@business_access_required
def kb_faqs_export_csv(request: HttpRequest) -> HttpResponse:
    """Exports all FAQs for business as CSV."""
    business = get_current_business(request)
    faqs = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.FAQ).order_by('question')

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{business.slug or business.pk}_faqs.csv"'

    writer = csv.writer(response)
    writer.writerow(['Question', 'Answer', 'Category', 'Active'])
    for f in faqs:
        writer.writerow([f.question, f.answer, f.category, 'Yes' if f.is_active else 'No'])

    return response


@login_required
@business_access_required
def kb_faqs_import_csv(request: HttpRequest) -> HttpResponse:
    """Imports FAQs from uploaded CSV."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_faqs')

    if request.method == 'POST':
        form = CSVImportForm(request.POST, request.FILES)
        if form.is_valid():
            csv_file = form.cleaned_data['csv_file']
            try:
                decoded = csv_file.read().decode('utf-8-sig', errors='replace')
                reader = csv.DictReader(io.StringIO(decoded))
                imported_count = 0

                source, _ = KnowledgeSource.objects.get_or_create(
                    business=business,
                    source_type=KnowledgeSource.SourceType.FAQ,
                    defaults={'title': f"{business.name} FAQs", 'status': KnowledgeSource.Status.INDEXED},
                )

                for row in reader:
                    q = row.get('Question', '').strip()
                    a = row.get('Answer', '').strip()
                    cat = row.get('Category', '').strip()
                    active_str = row.get('Active', 'Yes').strip().lower()
                    is_act = active_str in ('yes', 'true', '1')

                    if q and a:
                        item = KnowledgeItem(
                            business=business,
                            source=source,
                            item_type=KnowledgeItem.ItemType.FAQ,
                            question=q,
                            answer=a,
                            is_active=is_act,
                        )
                        item.category = cat
                        item.save()
                        index_knowledge_item_task(item.id)
                        imported_count += 1

                messages.success(request, f"Successfully imported and indexed {imported_count} FAQs.")
                return redirect('kb_faqs')
            except Exception as exc:
                messages.error(request, f"Failed to parse CSV: {exc}")
    else:
        form = CSVImportForm()

    return render(request, 'knowledge_base/csv_import.html', {'form': form, 'item_type_label': 'FAQs'})


# ── 4. Products & Catalog ────────────────────────────────────────────────────────

@login_required
@business_access_required
def kb_products_view(request: HttpRequest) -> HttpResponse:
    """Lists products with category filtering, stock status, and search."""
    business = get_current_business(request)
    category = request.GET.get('category')
    stock = request.GET.get('stock')
    search_q = request.GET.get('q', '').strip()

    qs = KnowledgeItem.objects.filter(
        business=business, item_type=KnowledgeItem.ItemType.PRODUCT
    ).order_by('-updated_at')

    if category:
        qs = qs.filter(category=category)
    if stock:
        qs = qs.filter(availability_status=stock)
    if search_q:
        qs = qs.filter(Q(source__title__icontains=search_q) | Q(sku__icontains=search_q) | Q(content__icontains=search_q))

    categories = (
        KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.PRODUCT)
        .values_list('additional_data__category', flat=True)
        .distinct()
    )

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'knowledge_base/products.html', {
        'page_obj': page_obj,
        'categories': [c for c in categories if c],
        'selected_category': category,
        'stock_statuses': KnowledgeItem.ProductAvailability.choices,
        'selected_stock': stock,
        'search_q': search_q,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_product_create_view(request: HttpRequest) -> HttpResponse:
    """Adds a new product to knowledge base."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_products')

    if request.method == 'POST':
        form = ProductForm(request.POST)
        if form.is_valid():
            prod = form.save(commit=False)
            prod.business = business
            prod.item_type = KnowledgeItem.ItemType.PRODUCT

            prod_name = form.cleaned_data.get('name') or "Product"
            source = KnowledgeSource.objects.create(
                business=business,
                source_type=KnowledgeSource.SourceType.PRODUCT,
                title=prod_name,
                status=KnowledgeSource.Status.INDEXED,
            )
            prod.source = source
            prod.save()

            index_knowledge_item_task(prod.id)
            messages.success(request, f"Product '{prod.name}' saved and indexed.")
            return redirect('kb_products')
    else:
        form = ProductForm()

    return render(request, 'knowledge_base/product_form.html', {'form': form, 'is_edit': False})


@login_required
@business_access_required
def kb_product_edit_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Edits an existing product."""
    business = get_current_business(request)
    prod = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.PRODUCT)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_products')

    if request.method == 'POST':
        form = ProductForm(request.POST, instance=prod)
        if form.is_valid():
            prod = form.save()
            index_knowledge_item_task(prod.id)
            messages.success(request, f"Product '{prod.name}' updated and re-indexed.")
            return redirect('kb_products')
    else:
        form = ProductForm(instance=prod)

    return render(request, 'knowledge_base/product_form.html', {'form': form, 'is_edit': True, 'product': prod})


@login_required
@business_access_required
@require_POST
def kb_product_delete_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Deletes a product and its chunks."""
    business = get_current_business(request)
    prod = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.PRODUCT)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_products')

    src = prod.source
    KnowledgeChunk.objects.filter(item=prod).delete()
    prod.delete()
    if src:
        src.chunk_count = KnowledgeChunk.objects.filter(source=src).count()
        src.save(update_fields=['metadata', 'updated_at'])
    messages.success(request, "Product deleted.")
    return redirect('kb_products')


@login_required
@business_access_required
def kb_products_export_csv(request: HttpRequest) -> HttpResponse:
    """Exports products as CSV."""
    business = get_current_business(request)
    products = KnowledgeItem.objects.filter(business=business, item_type=KnowledgeItem.ItemType.PRODUCT).order_by('source__title')

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{business.slug or business.pk}_products.csv"'

    writer = csv.writer(response)
    writer.writerow(['Name', 'SKU', 'Price', 'Currency', 'Category', 'Stock Status', 'Description', 'URL', 'Active'])
    for p in products:
        writer.writerow([
            p.name, p.sku, p.price or '', p.currency, p.category, p.stock_status, p.description, p.url,
            'Yes' if p.is_active else 'No'
        ])

    return response


@login_required
@business_access_required
def kb_products_import_csv(request: HttpRequest) -> HttpResponse:
    """Imports products from CSV."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_products')

    if request.method == 'POST':
        form = CSVImportForm(request.POST, request.FILES)
        if form.is_valid():
            csv_file = form.cleaned_data['csv_file']
            try:
                decoded = csv_file.read().decode('utf-8-sig', errors='replace')
                reader = csv.DictReader(io.StringIO(decoded))
                imported_count = 0

                source, _ = KnowledgeSource.objects.get_or_create(
                    business=business,
                    source_type=KnowledgeSource.SourceType.PRODUCT,
                    defaults={'title': f"{business.name} Products", 'status': KnowledgeSource.Status.INDEXED},
                )

                for row in reader:
                    name = row.get('Name', '').strip()
                    if not name:
                        continue
                    sku = row.get('SKU', '').strip()
                    price_val = row.get('Price', '').strip()
                    price = float(price_val) if price_val else None
                    curr = row.get('Currency', 'BDT').strip() or 'BDT'
                    cat = row.get('Category', '').strip()
                    stock = row.get('Stock Status', 'IN_STOCK').strip().upper()
                    desc = row.get('Description', '').strip()
                    url = row.get('URL', '').strip()
                    is_act = row.get('Active', 'Yes').strip().lower() in ('yes', 'true', '1')

                    source = KnowledgeSource.objects.create(
                        business=business,
                        source_type=KnowledgeSource.SourceType.PRODUCT,
                        title=name,
                        status=KnowledgeSource.Status.INDEXED,
                    )
                    item = KnowledgeItem(
                        business=business,
                        source=source,
                        item_type=KnowledgeItem.ItemType.PRODUCT,
                        sku=sku,
                        price=price,
                        currency=curr,
                        availability_status=stock if stock in KnowledgeItem.ProductAvailability.values else KnowledgeItem.ProductAvailability.IN_STOCK,
                        content=desc,
                        product_url=url,
                        is_active=is_act,
                    )
                    item.category = cat
                    item.save()
                    index_knowledge_item_task(item.id)
                    imported_count += 1

                messages.success(request, f"Successfully imported and indexed {imported_count} products.")
                return redirect('kb_products')
            except Exception as exc:
                messages.error(request, f"Failed to parse CSV: {exc}")
    else:
        form = CSVImportForm()

    return render(request, 'knowledge_base/csv_import.html', {'form': form, 'item_type_label': 'Products'})


# ── 5. Services & Offerings ──────────────────────────────────────────────────────

@login_required
@business_access_required
def kb_services_view(request: HttpRequest) -> HttpResponse:
    """Lists services."""
    business = get_current_business(request)
    services = KnowledgeItem.objects.filter(
        business=business, item_type=KnowledgeItem.ItemType.SERVICE
    ).order_by('-updated_at')

    return render(request, 'knowledge_base/services.html', {
        'services': services,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_service_create_view(request: HttpRequest) -> HttpResponse:
    """Creates a new service."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_services')

    if request.method == 'POST':
        form = ServiceForm(request.POST)
        if form.is_valid():
            srv = form.save(commit=False)
            srv.business = business
            srv.item_type = KnowledgeItem.ItemType.SERVICE

            srv_name = form.cleaned_data.get('name') or "Service"
            source = KnowledgeSource.objects.create(
                business=business,
                source_type=KnowledgeSource.SourceType.SERVICE,
                title=srv_name,
                status=KnowledgeSource.Status.INDEXED,
            )
            srv.source = source
            srv.save()

            index_knowledge_item_task(srv.id)
            messages.success(request, f"Service '{srv.name}' created and indexed.")
            return redirect('kb_services')
    else:
        form = ServiceForm()

    return render(request, 'knowledge_base/service_form.html', {'form': form, 'is_edit': False})


@login_required
@business_access_required
def kb_service_edit_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Edits a service."""
    business = get_current_business(request)
    srv = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.SERVICE)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_services')

    if request.method == 'POST':
        form = ServiceForm(request.POST, instance=srv)
        if form.is_valid():
            srv = form.save()
            index_knowledge_item_task(srv.id)
            messages.success(request, f"Service '{srv.name}' updated.")
            return redirect('kb_services')
    else:
        form = ServiceForm(instance=srv)

    return render(request, 'knowledge_base/service_form.html', {'form': form, 'is_edit': True, 'service': srv})


@login_required
@business_access_required
@require_POST
def kb_service_delete_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Deletes a service."""
    business = get_current_business(request)
    srv = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.SERVICE)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_services')

    src = srv.source
    KnowledgeChunk.objects.filter(item=srv).delete()
    srv.delete()
    if src:
        src.chunk_count = KnowledgeChunk.objects.filter(source=src).count()
        src.save(update_fields=['metadata', 'updated_at'])
    messages.success(request, "Service deleted.")
    return redirect('kb_services')


# ── 6. Policies ──────────────────────────────────────────────────────────────────

@login_required
@business_access_required
def kb_policies_view(request: HttpRequest) -> HttpResponse:
    """Lists business policies."""
    business = get_current_business(request)
    policies = KnowledgeItem.objects.filter(
        business=business, item_type=KnowledgeItem.ItemType.POLICY
    ).order_by('-updated_at')

    return render(request, 'knowledge_base/policies.html', {
        'policies': policies,
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_policy_create_view(request: HttpRequest) -> HttpResponse:
    """Creates a new policy."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_policies')

    if request.method == 'POST':
        form = PolicyForm(request.POST)
        if form.is_valid():
            pol = form.save(commit=False)
            pol.business = business
            pol.item_type = KnowledgeItem.ItemType.POLICY

            pol_name = form.cleaned_data.get('name') or "Policy"
            source = KnowledgeSource.objects.create(
                business=business,
                source_type=KnowledgeSource.SourceType.POLICY,
                title=pol_name,
                status=KnowledgeSource.Status.INDEXED,
            )
            pol.source = source
            pol.save()

            index_knowledge_item_task(pol.id)
            messages.success(request, f"Policy '{pol.name}' created and indexed.")
            return redirect('kb_policies')
    else:
        form = PolicyForm()

    return render(request, 'knowledge_base/policy_form.html', {'form': form, 'is_edit': False})


@login_required
@business_access_required
def kb_policy_edit_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Edits a policy."""
    business = get_current_business(request)
    pol = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.POLICY)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_policies')

    if request.method == 'POST':
        form = PolicyForm(request.POST, instance=pol)
        if form.is_valid():
            pol = form.save()
            index_knowledge_item_task(pol.id)
            messages.success(request, f"Policy '{pol.name}' updated.")
            return redirect('kb_policies')
    else:
        form = PolicyForm(instance=pol)

    return render(request, 'knowledge_base/policy_form.html', {'form': form, 'is_edit': True, 'policy': pol})


@login_required
@business_access_required
@require_POST
def kb_policy_delete_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """Deletes a policy."""
    business = get_current_business(request)
    pol = get_object_or_404(KnowledgeItem, pk=item_id, business=business, item_type=KnowledgeItem.ItemType.POLICY)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_policies')

    src = pol.source
    KnowledgeChunk.objects.filter(item=pol).delete()
    pol.delete()
    if src:
        src.chunk_count = KnowledgeChunk.objects.filter(source=src).count()
        src.save(update_fields=['metadata', 'updated_at'])
    messages.success(request, "Policy deleted.")
    return redirect('kb_policies')


# ── 7. Documents (Upload & Management) ───────────────────────────────────────────

@login_required
@business_access_required
def kb_documents_view(request: HttpRequest) -> HttpResponse:
    """Lists uploaded documents with processing status and stats."""
    business = get_current_business(request)
    documents = KnowledgeDocument.objects.filter(business=business).select_related('source').order_by('-created_at')

    return render(request, 'knowledge_base/documents.html', {
        'documents': documents,
        'upload_form': DocumentUploadForm(),
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_document_upload_view(request: HttpRequest) -> HttpResponse:
    """Handles document file uploads and enqueues indexing."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_documents')

    if request.method == 'POST':
        form = DocumentUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.cleaned_data['file']
            # Subscription limit check
            can_upload, limit_err = KnowledgeLimitService.can_upload_document(business, uploaded_file.size)
            if not can_upload:
                messages.error(request, limit_err)
                return redirect('kb_documents')

            title = form.cleaned_data['title'].strip() or uploaded_file.name
            description = form.cleaned_data['description'].strip()

            ext = os.path.splitext(uploaded_file.name)[1].lower()
            file_type_map = {
                '.pdf': KnowledgeDocument.FileType.PDF,
                '.docx': KnowledgeDocument.FileType.DOCX,
                '.xlsx': KnowledgeDocument.FileType.XLSX,
                '.csv': KnowledgeDocument.FileType.CSV,
                '.txt': KnowledgeDocument.FileType.TXT,
                '.md': KnowledgeDocument.FileType.OTHER,
            }
            ftype = file_type_map.get(ext, KnowledgeDocument.FileType.TXT)

            # Compute sha256 hash of file contents
            hasher = hashlib.sha256()
            for chunk in uploaded_file.chunks():
                hasher.update(chunk)
            file_hash = hasher.hexdigest()

            with transaction.atomic():
                source = KnowledgeSource.objects.create(
                    business=business,
                    source_type=KnowledgeSource.SourceType.DOCUMENT,
                    title=title,
                    description=description,
                    status=KnowledgeSource.Status.QUEUED,
                )

                doc = KnowledgeDocument.objects.create(
                    business=business,
                    source=source,
                    file=uploaded_file,
                    original_filename=uploaded_file.name,
                    file_type=ftype,
                    mime_type=uploaded_file.content_type or 'application/octet-stream',
                    file_size_bytes=uploaded_file.size,
                    file_hash=file_hash,
                )

            # Enqueue asynchronous or immediate indexing
            try:
                index_document_task.delay(doc.id)
            except Exception as exc:
                logger.warning("Could not dispatch index_document_task: %s", exc)

            messages.success(request, f"Document '{title}' uploaded. Background processing and indexing started.")
            return redirect('kb_documents')
        else:
            for error in form.errors.values():
                messages.error(request, error)

    return redirect('kb_documents')


@login_required
@business_access_required
@require_POST
def kb_document_delete_view(request: HttpRequest, doc_id: int) -> HttpResponse:
    """Deletes document and parent source."""
    business = get_current_business(request)
    doc = get_object_or_404(KnowledgeDocument, pk=doc_id, business=business)

    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_documents')

    source = doc.source
    # Delete file from storage
    try:
        if doc.file and os.path.exists(doc.file.path):
            os.remove(doc.file.path)
    except Exception as exc:
        logger.warning("Could not remove file for doc #%d: %s", doc_id, exc)

    source.delete()  # Cascades to doc and chunks
    messages.success(request, f"Document '{doc.original_filename}' deleted.")
    return redirect('kb_documents')


@login_required
@business_access_required
@require_POST
def kb_document_reindex_view(request: HttpRequest, doc_id: int) -> HttpResponse:
    """Reindexes an existing document."""
    business = get_current_business(request)
    doc = get_object_or_404(KnowledgeDocument, pk=doc_id, business=business)

    index_document_task.delay(doc.id)
    messages.success(request, f"Re-indexing queued for document '{doc.original_filename}'.")
    return redirect('kb_documents')


# ── 8. Website Knowledge Sources ─────────────────────────────────────────────────

@login_required
@business_access_required
def kb_websites_view(request: HttpRequest) -> HttpResponse:
    """Lists website sources and allows adding new URLs."""
    business = get_current_business(request)
    sources = KnowledgeSource.objects.filter(
        business=business, source_type=KnowledgeSource.SourceType.WEBSITE
    ).order_by('-created_at')

    return render(request, 'knowledge_base/websites.html', {
        'sources': sources,
        'website_form': WebsiteSourceForm(),
        'is_admin': _is_admin(request.user, business),
    })


@login_required
@business_access_required
def kb_website_create_view(request: HttpRequest) -> HttpResponse:
    """Validates URL with SSRF protection and starts website crawl."""
    business = get_current_business(request)
    if not _is_admin(request.user, business):
        messages.error(request, "Permission denied.")
        return redirect('kb_websites')

    if request.method == 'POST':
        form = WebsiteSourceForm(request.POST)
        if form.is_valid():
            # Subscription limit check
            can_import, limit_err = KnowledgeLimitService.can_import_website(business)
            if not can_import:
                messages.error(request, limit_err)
                return redirect('kb_websites')

            url = form.cleaned_data['website_url']
            title = form.cleaned_data['title'].strip() or url

            # Run SSRF safety validation upfront
            try:
                safe_url = WebsiteImporter.validate_url_safety(url)
            except WebsiteImportError as exc:
                messages.error(request, f"Security Error: {exc}")
                return redirect('kb_websites')

            source = KnowledgeSource.objects.create(
                business=business,
                source_type=KnowledgeSource.SourceType.WEBSITE,
                title=title,
                website_url=safe_url,
                status=KnowledgeSource.Status.QUEUED,
            )

            index_website_task.delay(source.id)
            messages.success(request, f"Website '{title}' added. Crawling and indexing started.")
            return redirect('kb_websites')
        else:
            for err in form.errors.values():
                messages.error(request, err)

    return redirect('kb_websites')


# ── 9. Knowledge Testing / RAG Simulator ─────────────────────────────────────────

@login_required
@business_access_required
def kb_testing_view(request: HttpRequest) -> HttpResponse:
    """
    Interactive testing simulator allowing agents/admins to test natural language
    queries against the business's vector knowledge base and inspect similarity scores.
    """
    business = get_current_business(request)
    query = request.GET.get('query', '').strip()
    top_k_str = request.GET.get('top_k', '4')
    min_score_str = request.GET.get('similarity_threshold', '0.65')

    try:
        top_k = int(top_k_str)
    except ValueError:
        top_k = 4

    try:
        min_score = float(min_score_str)
    except ValueError:
        min_score = 0.65

    results = None
    grounding_result = None
    simulated_answer = request.GET.get('simulated_answer', '').strip()

    if query:
        results = RAGEngine.retrieve_context(
            business=business,
            query_text=query,
            top_k=top_k,
            min_score=min_score,
            log_search=True,
        )
        if simulated_answer and results:
            grounding_result = GroundingEvaluator.evaluate(simulated_answer, results.chunks)

    form = KnowledgeTestingForm(initial={'query': query, 'top_k': top_k, 'similarity_threshold': min_score})

    return render(request, 'knowledge_base/testing.html', {
        'form': form,
        'query': query,
        'simulated_answer': simulated_answer,
        'results': results,
        'grounding_result': grounding_result,
        'is_admin': _is_admin(request.user, business),
    })


# ── 10. Knowledge Settings ───────────────────────────────────────────────────────

@login_required
@business_access_required
def kb_settings_view(request: HttpRequest) -> HttpResponse:
    """Tenant-specific RAG and chunking settings configuration."""
    business = get_current_business(request)
    kb_settings = KnowledgeSettings.get_for_business(business)

    if request.method == 'POST':
        if not _is_admin(request.user, business):
            messages.error(request, "Permission denied.")
            return redirect('kb_settings')

        form = KnowledgeSettingsForm(request.POST, instance=kb_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "Knowledge Base configuration updated successfully.")
            return redirect('kb_settings')
    else:
        form = KnowledgeSettingsForm(instance=kb_settings)

    return render(request, 'knowledge_base/settings.html', {
        'form': form,
        'is_admin': _is_admin(request.user, business),
    })


# ── 11. Indexing History & Search Logs ────────────────────────────────────────────

@login_required
@business_access_required
def kb_history_view(request: HttpRequest) -> HttpResponse:
    """Audit logs for indexing jobs and customer search telemetry."""
    business = get_current_business(request)

    jobs = KnowledgeIndexingJob.objects.filter(
        business=business
    ).select_related('source').order_by('-created_at')[:30]

    searches = KnowledgeSearchLog.objects.filter(
        business=business
    ).order_by('-created_at')[:30]

    return render(request, 'knowledge_base/history.html', {
        'jobs': jobs,
        'searches': searches,
        'is_admin': _is_admin(request.user, business),
    })
