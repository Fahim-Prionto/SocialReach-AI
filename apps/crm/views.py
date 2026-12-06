"""
SocialReach AI CRM Views — Step 9
All views are tenant-isolated. Business is resolved from session via TenantMiddleware.
"""
from __future__ import annotations

import csv
import json
from decimal import Decimal, InvalidOperation
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum, Q, Avg
from django.http import (
    HttpResponse, JsonResponse, Http404, HttpResponseForbidden, FileResponse
)
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership
from apps.crm.models import (
    CRMSettings, LeadSource, PipelineStage, ProductService,
    Customer, CustomerNote, CustomerDocument, Lead, LeadActivity,
    CRMActivity, FollowUp, Sale, SaleItem, Quotation, QuotationItem,
    Invoice, InvoiceItem, Payment, SalesTarget, CommissionRule, CommissionRecord,
)
from apps.crm.services import (
    seed_default_crm_data, convert_lead_to_customer,
    generate_sale_number, generate_invoice_number,
    generate_quotation_number, generate_payment_number,
    recalculate_sale, recalculate_quotation, recalculate_invoice,
    record_payment, calculate_commission_for_sale,
    validate_payment_data, reverse_payment, can_cancel_invoice,
    transition_commission_status,
)

User = get_user_model()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _require_business(request):
    """Return current business or raise Http404."""
    business = get_current_business(request)
    if business is None:
        raise Http404("No active business selected.")
    return business


def _business_customer_or_404(business, pk):
    return get_object_or_404(Customer, pk=pk, business=business)


def _business_lead_or_404(business, pk):
    return get_object_or_404(Lead, pk=pk, business=business)


def _business_sale_or_404(business, pk):
    return get_object_or_404(Sale, pk=pk, business=business)


def _is_admin(request, business):
    """Return True if user is Business Admin or has MANAGER role for this business."""
    if request.user.role == 'BUSINESS_ADMIN':
        return True
    mem = BusinessMembership.objects.filter(
        business=business, user=request.user, status='ACTIVE'
    ).first()
    return mem and mem.role in ('BUSINESS_ADMIN', 'MANAGER')


def _get_members(business):
    """Return active members of a business."""
    return (
        User.objects.filter(
            business_memberships__business=business,
            business_memberships__status='ACTIVE',
        ).distinct()
    )


# ---------------------------------------------------------------------------
# CRM Overview Dashboard
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def crm_overview(request):
    business = _require_business(request)
    seed_default_crm_data(business)

    today = timezone.now().date()
    month_start = today.replace(day=1)
    last_month_start = (month_start - timedelta(days=1)).replace(day=1)

    total_customers = Customer.objects.filter(business=business, status='ACTIVE').count()
    total_leads = Lead.objects.filter(business=business).count()
    new_leads_month = Lead.objects.filter(business=business, created_at__date__gte=month_start).count()
    active_leads = Lead.objects.filter(
        business=business, is_converted=False
    ).exclude(stage__is_won=True).exclude(stage__is_lost=True).count()

    sales_qs = Sale.objects.filter(business=business, status__in=['COMPLETED', 'PROCESSING'])
    total_sales_value = sales_qs.aggregate(t=Sum('total_amount'))['t'] or Decimal('0')
    monthly_revenue = sales_qs.filter(sale_date__gte=month_start).aggregate(t=Sum('total_amount'))['t'] or Decimal('0')

    outstanding = Invoice.objects.filter(
        business=business, status__in=['ISSUED', 'PARTIALLY_PAID', 'OVERDUE']
    ).aggregate(due=Sum('due_amount'))['due'] or Decimal('0')

    # Conversion rate
    converted = Lead.objects.filter(business=business, is_converted=True).count()
    conversion_rate = round((converted / total_leads * 100) if total_leads else 0, 1)

    recent_leads = Lead.objects.filter(business=business).select_related(
        'stage', 'assigned_to', 'customer'
    ).order_by('-created_at')[:6]

    recent_customers = Customer.objects.filter(business=business).select_related(
        'assigned_to'
    ).order_by('-created_at')[:6]

    recent_sales = Sale.objects.filter(business=business).select_related(
        'customer', 'salesperson'
    ).order_by('-created_at')[:6]

    upcoming_followups = FollowUp.objects.filter(
        business=business,
        status='PENDING',
        scheduled_date__gte=today,
        scheduled_date__lte=today + timedelta(days=7),
    ).select_related('customer', 'lead', 'assigned_to').order_by('scheduled_date')[:5]

    pending_quotations = Quotation.objects.filter(
        business=business, status__in=['DRAFT', 'SENT']
    ).select_related('customer').order_by('-created_at')[:5]

    overdue_invoices = Invoice.objects.filter(
        business=business, status__in=['OVERDUE', 'PARTIALLY_PAID']
    ).select_related('customer').order_by('due_date')[:5]

    # Pipeline value by stage
    pipeline_stages = PipelineStage.objects.filter(
        business=business, is_active=True
    ).annotate(
        lead_count=Count('leads', filter=Q(leads__is_converted=False)),
        stage_value=Sum('leads__estimated_value', filter=Q(leads__is_converted=False)),
    ).order_by('sort_order')

    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)

    ctx = {
        'page_title': 'CRM Overview',
        'crm_settings': crm_settings,
        'total_customers': total_customers,
        'total_leads': total_leads,
        'new_leads_month': new_leads_month,
        'active_leads': active_leads,
        'total_sales_value': total_sales_value,
        'monthly_revenue': monthly_revenue,
        'outstanding': outstanding,
        'conversion_rate': conversion_rate,
        'recent_leads': recent_leads,
        'recent_customers': recent_customers,
        'recent_sales': recent_sales,
        'upcoming_followups': upcoming_followups,
        'pending_quotations': pending_quotations,
        'overdue_invoices': overdue_invoices,
        'pipeline_stages': pipeline_stages,
    }
    return render(request, 'crm/overview.html', ctx)


# ---------------------------------------------------------------------------
# CRM Settings
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def crm_settings_view(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    if request.method == 'POST':
        for field in ['crm_name', 'currency', 'currency_symbol', 'invoice_prefix',
                      'quotation_prefix', 'sale_prefix', 'payment_prefix',
                      'default_payment_terms', 'commission_type']:
            val = request.POST.get(field, '').strip()
            if val:
                setattr(crm_settings, field, val)
        try:
            crm_settings.default_tax_rate = Decimal(request.POST.get('default_tax_rate', '0'))
            crm_settings.default_commission_rate = Decimal(request.POST.get('default_commission_rate', '5'))
        except (InvalidOperation, ValueError):
            pass
        crm_settings.save()
        messages.success(request, 'CRM settings updated.')
        return redirect('crm_settings')
    return render(request, 'crm/settings.html', {'crm_settings': crm_settings})


# ---------------------------------------------------------------------------
# Customer Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def customer_list(request):
    business = _require_business(request)
    seed_default_crm_data(business)
    qs = Customer.objects.filter(business=business).select_related('assigned_to', 'source')

    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(phone_number__icontains=q) | Q(company_name__icontains=q))
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    category = request.GET.get('category', '')
    if category:
        qs = qs.filter(category=category)
    employee = request.GET.get('employee', '')
    if employee:
        qs = qs.filter(assigned_to_id=employee)

    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/customer_list.html', {
        'customers': qs,
        'q': q, 'status_filter': status, 'category_filter': category,
        'members': _get_members(business),
        'crm_settings': crm_settings,
        'lead_sources': LeadSource.objects.filter(business=business, is_active=True),
    })


@login_required
@business_access_required
def customer_create(request):
    business = _require_business(request)
    seed_default_crm_data(business)
    if request.method == 'POST':
        p = request.POST
        # Duplicate check by phone or email
        phone = (p.get('phone_number') or p.get('phone') or '').strip()
        email = p.get('email', '').strip()
        full_name = (p.get('full_name') or p.get('name') or '').strip()
        if phone and Customer.objects.filter(business=business, phone_number=phone).exists():
            messages.warning(request, f'A customer with phone {phone} already exists.')
        elif email and Customer.objects.filter(business=business, email=email).exists():
            messages.warning(request, f'A customer with email {email} already exists.')
        else:
            source_id = p.get('source') or p.get('source_id') or None
            assigned_id = p.get('assigned_to') or p.get('assigned_to_id') or None
            Customer.objects.create(
                business=business,
                full_name=full_name,
                phone_number=phone,
                alt_phone_number=p.get('alt_phone_number', '').strip(),
                email=email,
                category=p.get('category', 'INDIVIDUAL'),
                status=p.get('status', 'ACTIVE'),
                street_address=(p.get('street_address') or p.get('address') or '').strip(),
                city=p.get('city', '').strip(),
                district=p.get('district', '').strip(),
                postal_code=p.get('postal_code', '').strip(),
                country=p.get('country', 'Bangladesh').strip(),
                company_name=p.get('company_name', '').strip(),
                industry=p.get('industry', '').strip(),
                website=p.get('website', '').strip(),
                designation=p.get('designation', '').strip(),
                tags=p.get('tags', '').strip(),
                description=p.get('description', '').strip(),
                internal_notes=p.get('internal_notes', '').strip(),
                source_id=source_id,
                assigned_to_id=assigned_id,
                created_by=request.user,
            )
            messages.success(request, 'Customer created successfully.')
            return redirect('crm_customer_list')
    initial_cust = {
        'name': request.GET.get('name', ''),
        'phone': request.GET.get('phone', ''),
        'email': request.GET.get('email', ''),
    }
    members = _get_members(business)
    sources = LeadSource.objects.filter(business=business, is_active=True)
    return render(request, 'crm/customer_form.html', {
        'is_create': True,
        'customer': initial_cust,
        'lead_sources': sources,
        'sources': sources,
        'members': members,
        'employees': members,
    })


@login_required
@business_access_required
def customer_detail(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    activities = CRMActivity.objects.filter(business=business, customer=customer).select_related('performed_by').order_by('-activity_date')[:20]
    leads = Lead.objects.filter(business=business, customer=customer).select_related('stage').order_by('-created_at')
    sales = Sale.objects.filter(business=business, customer=customer).order_by('-sale_date')[:10]
    quotations = Quotation.objects.filter(business=business, customer=customer).order_by('-created_at')[:10]
    invoices = Invoice.objects.filter(business=business, customer=customer).order_by('-created_at')[:10]
    notes = CustomerNote.objects.filter(customer=customer).select_related('created_by').order_by('-created_at')[:10]
    documents = CustomerDocument.objects.filter(customer=customer).select_related('uploaded_by').order_by('-created_at')
    followups = FollowUp.objects.filter(business=business, customer=customer).order_by('-scheduled_date')[:10]
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/customer_detail.html', {
        'customer': customer,
        'activities': activities,
        'leads': leads,
        'sales': sales,
        'quotations': quotations,
        'invoices': invoices,
        'notes': notes,
        'documents': documents,
        'followups': followups,
        'crm_settings': crm_settings,
        'members': _get_members(business),
    })


@login_required
@business_access_required
def customer_edit(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    if request.method == 'POST':
        p = request.POST
        customer.full_name = p.get('full_name', customer.full_name).strip()
        customer.phone_number = p.get('phone_number', customer.phone_number).strip()
        customer.alt_phone_number = p.get('alt_phone_number', '').strip()
        customer.email = p.get('email', '').strip()
        customer.category = p.get('category', customer.category)
        customer.status = p.get('status', customer.status)
        customer.street_address = (p.get('street_address') or p.get('address') or '').strip()
        customer.city = p.get('city', '').strip()
        customer.district = p.get('district', '').strip()
        customer.postal_code = p.get('postal_code', '').strip()
        customer.country = p.get('country', 'Bangladesh').strip()
        customer.company_name = p.get('company_name', '').strip()
        customer.industry = p.get('industry', '').strip()
        customer.website = p.get('website', '').strip()
        customer.designation = p.get('designation', '').strip()
        customer.tags = p.get('tags', '').strip()
        customer.description = p.get('description', '').strip()
        customer.internal_notes = p.get('internal_notes', '').strip()
        source_id = p.get('source') or p.get('source_id') or None
        assigned_id = p.get('assigned_to') or p.get('assigned_to_id') or None
        customer.source_id = source_id
        customer.assigned_to_id = assigned_id
        customer.save()
        messages.success(request, 'Customer updated.')
        return redirect('crm_customer_detail', pk=pk)
    sources = LeadSource.objects.filter(business=business, is_active=True)
    members = _get_members(business)
    return render(request, 'crm/customer_form.html', {
        'is_create': False,
        'customer': customer,
        'lead_sources': sources,
        'sources': sources,
        'members': members,
        'employees': members,
    })


@login_required
@business_access_required
@require_POST
def customer_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    customer = _business_customer_or_404(business, pk)
    if customer.sales.exists() or customer.invoices.exists():
        messages.error(request, 'Cannot delete a customer with sales or invoices. Deactivate instead.')
        return redirect('crm_customer_detail', pk=pk)
    customer.delete()
    messages.success(request, 'Customer deleted.')
    return redirect('crm_customer_list')


@login_required
@business_access_required
@require_POST
def customer_toggle_status(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    customer.status = 'INACTIVE' if customer.status == 'ACTIVE' else 'ACTIVE'
    customer.save(update_fields=['status'])
    messages.success(request, f'Customer marked as {customer.get_status_display()}.')
    return redirect('crm_customer_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def customer_add_note(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    note_text = request.POST.get('note', '').strip()
    if note_text:
        CustomerNote.objects.create(customer=customer, note=note_text, created_by=request.user)
        messages.success(request, 'Note added.')
    return redirect('crm_customer_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def customer_log_activity(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    p = request.POST
    CRMActivity.objects.create(
        business=business,
        customer=customer,
        activity_type=p.get('activity_type', 'NOTE'),
        subject=(p.get('subject') or p.get('title') or '').strip(),
        description=p.get('description', '').strip(),
        activity_date=p.get('activity_date') or timezone.now(),
        performed_by=request.user,
        next_followup_date=p.get('next_followup_date') or None,
    )
    messages.success(request, 'Activity logged.')
    return redirect('crm_customer_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def customer_upload_doc(request, pk):
    business = _require_business(request)
    customer = _business_customer_or_404(business, pk)
    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        messages.error(request, 'No file selected.')
        return redirect('crm_customer_detail', pk=pk)
    allowed = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.png', '.jpg', '.jpeg'}
    import os
    ext = os.path.splitext(uploaded_file.name)[1].lower()
    if ext not in allowed:
        messages.error(request, f'File type {ext} not allowed.')
        return redirect('crm_customer_detail', pk=pk)
    if uploaded_file.size > 10 * 1024 * 1024:
        messages.error(request, 'File size exceeds 10 MB limit.')
        return redirect('crm_customer_detail', pk=pk)
    # Validate magic bytes against executables / scripts
    uploaded_file.seek(0)
    header = uploaded_file.read(16)
    uploaded_file.seek(0)
    blocked_magic = [b'MZ', b'\x7fELF', b'#!/', b'<?php', b'<script']
    for bad in blocked_magic:
        if header.startswith(bad):
            messages.error(request, 'Executable or script files are not allowed.')
            return redirect('crm_customer_detail', pk=pk)
    CustomerDocument.objects.create(
        customer=customer,
        name=(request.POST.get('name') or request.POST.get('title') or uploaded_file.name).strip(),
        file=uploaded_file,
        file_size=uploaded_file.size,
        uploaded_by=request.user,
    )
    messages.success(request, 'Document uploaded.')
    return redirect('crm_customer_detail', pk=pk)


@login_required
@business_access_required
def customer_document_download(request, customer_pk, doc_pk):
    """
    Secure authenticated customer document download.
    Enforces multi-tenant isolation, sets X-Content-Type-Options: nosniff,
    and returns document as attachment.
    """
    business = _require_business(request)
    customer = get_object_or_404(Customer, pk=customer_pk, business=business)
    doc = get_object_or_404(CustomerDocument, pk=doc_pk, customer=customer)

    if not doc.file:
        raise Http404("Document file not found.")

    import os
    filename = os.path.basename(doc.file.name)
    display_name = (doc.name or filename).strip()
    if not os.path.splitext(display_name)[1] and os.path.splitext(filename)[1]:
        display_name += os.path.splitext(filename)[1]

    try:
        response = FileResponse(doc.file.open('rb'), as_attachment=True, filename=display_name)
    except Exception:
        raise Http404("Document could not be accessed.")

    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@business_access_required
def customer_export_csv(request):
    business = _require_business(request)
    qs = Customer.objects.filter(business=business).select_related('assigned_to', 'source')
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="customers.csv"'
    writer = csv.writer(response)
    writer.writerow(['Name', 'Phone', 'Email', 'Category', 'Status', 'Company', 'City', 'Assigned To', 'Created'])
    for c in qs:
        writer.writerow([c.full_name, c.phone_number, c.email, c.category, c.status,
                         c.company_name, c.city, c.assigned_to.get_full_name() if c.assigned_to else '',
                         c.created_at.strftime('%Y-%m-%d')])
    return response


# ---------------------------------------------------------------------------
# Lead Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def lead_list(request):
    business = _require_business(request)
    seed_default_crm_data(business)
    qs = Lead.objects.filter(business=business).select_related('stage', 'assigned_to', 'customer', 'source')

    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(contact_name__icontains=q) | Q(email__icontains=q) | Q(company_name__icontains=q))
    stage_id = request.GET.get('stage', '')
    if stage_id:
        qs = qs.filter(stage_id=stage_id)
    priority = request.GET.get('priority', '')
    if priority:
        qs = qs.filter(priority=priority)
    employee = request.GET.get('employee', '')
    if employee:
        qs = qs.filter(assigned_to_id=employee)
    converted = request.GET.get('converted', '')
    if converted == '1':
        qs = qs.filter(is_converted=True)
    elif converted == '0':
        qs = qs.filter(is_converted=False)
    source_id = request.GET.get('source', '')
    if source_id:
        qs = qs.filter(source_id=source_id)

    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/lead_list.html', {
        'leads': qs,
        'q': q,
        'stages': PipelineStage.objects.filter(business=business, is_active=True),
        'lead_sources': LeadSource.objects.filter(business=business, is_active=True),
        'members': _get_members(business),
        'crm_settings': crm_settings,
        'priority_choices': Lead.Priority.choices,
    })


@login_required
@business_access_required
def lead_kanban(request):
    business = _require_business(request)
    seed_default_crm_data(business)
    stages = PipelineStage.objects.filter(business=business, is_active=True).order_by('sort_order')
    stage_leads = {}
    kanban_columns = []
    for stage in stages:
        leads_in_stage = list(Lead.objects.filter(
            business=business, stage=stage, is_converted=False
        ).select_related('customer', 'assigned_to', 'interested_product').order_by('-created_at'))
        stage_val = sum((l.estimated_value or Decimal('0.00') for l in leads_in_stage), Decimal('0.00'))
        stage_leads[stage.id] = leads_in_stage
        kanban_columns.append({
            'stage': stage,
            'leads': leads_in_stage,
            'stage_value': stage_val,
        })
    unassigned_leads = Lead.objects.filter(
        business=business, stage__isnull=True, is_converted=False
    ).select_related('customer', 'assigned_to')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/lead_kanban.html', {
        'stages': stages,
        'kanban_columns': kanban_columns,
        'stage_leads': stage_leads,
        'unassigned_leads': unassigned_leads,
        'crm_settings': crm_settings,
        'members': _get_members(business),
    })


@login_required
@business_access_required
def lead_create(request):
    business = _require_business(request)
    seed_default_crm_data(business)
    if request.method == 'POST':
        p = request.POST
        stage_id = p.get('stage') or p.get('stage_id') or None
        source_id = p.get('source') or p.get('source_id') or None
        assigned_id = p.get('assigned_to') or p.get('assigned_to_id') or None
        product_id = p.get('interested_product') or None
        customer_id = p.get('customer') or p.get('customer_id') or None
        contact_id = p.get('contact_id') or None
        conversation_id = p.get('conversation_id') or None
        try:
            est_value = Decimal(p.get('estimated_value', '0') or '0')
            probability = Decimal(p.get('probability', '50') or '50')
        except (InvalidOperation, ValueError):
            est_value = Decimal('0')
            probability = Decimal('50')
        lead = Lead.objects.create(
            business=business,
            title=(p.get('title') or p.get('name') or '').strip(),
            contact_name=(p.get('contact_name') or p.get('name') or '').strip(),
            phone_number=(p.get('phone_number') or p.get('phone') or '').strip(),
            email=p.get('email', '').strip(),
            company_name=p.get('company_name', '').strip(),
            stage_id=stage_id,
            source_id=source_id,
            interested_product_id=product_id,
            priority=p.get('priority', 'MEDIUM'),
            estimated_value=est_value,
            probability=probability,
            expected_closing_date=p.get('expected_closing_date') or p.get('expected_close_date') or None,
            assigned_to_id=assigned_id,
            customer_id=customer_id,
            contact_id=contact_id,
            conversation_id=conversation_id,
            description=p.get('description', '').strip(),
            internal_notes=p.get('internal_notes', '').strip(),
            created_by=request.user,
        )
        LeadActivity.objects.create(
            lead=lead, business=business,
            activity_type='NOTE', subject='Lead Created',
            description='Lead was created.', performed_by=request.user,
        )
        messages.success(request, 'Lead created successfully.')
        if request.POST.get('redirect_to') == 'kanban':
            return redirect('crm_lead_kanban')
        return redirect('crm_lead_detail', pk=lead.pk)

    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    members = _get_members(business)
    initial_lead = {
        'name': request.GET.get('name', ''),
        'phone': request.GET.get('phone', ''),
        'email': request.GET.get('email', ''),
        'company_name': request.GET.get('company', ''),
        'contact_id': request.GET.get('contact_id', ''),
        'conversation_id': request.GET.get('conversation_id', ''),
    }
    return render(request, 'crm/lead_form.html', {
        'is_create': True,
        'lead': initial_lead,
        'stages': PipelineStage.objects.filter(business=business, is_active=True).order_by('sort_order'),
        'sources': LeadSource.objects.filter(business=business, is_active=True),
        'lead_sources': LeadSource.objects.filter(business=business, is_active=True),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'members': members,
        'employees': members,
        'crm_settings': crm_settings,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'priority_choices': Lead.Priority.choices,
    })


@login_required
@business_access_required
def lead_detail(request, pk):
    business = _require_business(request)
    lead = _business_lead_or_404(business, pk)
    activities = LeadActivity.objects.filter(lead=lead).select_related('performed_by').order_by('-activity_date')
    followups = FollowUp.objects.filter(business=business, lead=lead).order_by('-scheduled_date')
    quotations = Quotation.objects.filter(business=business, lead=lead).order_by('-created_at')
    sales = Sale.objects.filter(business=business, lead=lead).order_by('-sale_date')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/lead_detail.html', {
        'lead': lead,
        'activities': activities,
        'followups': followups,
        'quotations': quotations,
        'sales': sales,
        'crm_settings': crm_settings,
        'stages': PipelineStage.objects.filter(business=business, is_active=True),
        'members': _get_members(business),
    })


@login_required
@business_access_required
def lead_edit(request, pk):
    business = _require_business(request)
    lead = _business_lead_or_404(business, pk)
    if request.method == 'POST':
        p = request.POST
        old_stage = lead.stage
        lead.title = p.get('title', lead.title).strip()
        lead.contact_name = p.get('contact_name', '').strip()
        lead.phone_number = p.get('phone_number', '').strip()
        lead.email = p.get('email', '').strip()
        lead.company_name = p.get('company_name', '').strip()
        lead.stage_id = p.get('stage') or None
        lead.source_id = p.get('source') or None
        lead.interested_product_id = p.get('interested_product') or None
        lead.priority = p.get('priority', lead.priority)
        try:
            lead.estimated_value = Decimal(p.get('estimated_value', str(lead.estimated_value)))
            lead.probability = Decimal(p.get('probability', str(lead.probability)))
        except (InvalidOperation, ValueError):
            pass
        lead.expected_closing_date = p.get('expected_closing_date') or None
        lead.assigned_to_id = p.get('assigned_to') or None
        lead.customer_id = p.get('customer') or None
        lead.description = p.get('description', '').strip()
        lead.internal_notes = p.get('internal_notes', '').strip()
        lead.save()

        # Log stage change
        if old_stage != lead.stage:
            new_stage_name = lead.stage.name if lead.stage else 'Unassigned'
            LeadActivity.objects.create(
                lead=lead, business=business,
                activity_type='STAGE_CHANGE',
                subject='Stage Changed',
                description=f'Stage changed from "{old_stage}" to "{new_stage_name}".',
                performed_by=request.user,
            )
        messages.success(request, 'Lead updated.')
        return redirect('crm_lead_detail', pk=pk)
    return render(request, 'crm/lead_form.html', {
        'is_create': False,
        'lead': lead,
        'stages': PipelineStage.objects.filter(business=business, is_active=True),
        'lead_sources': LeadSource.objects.filter(business=business, is_active=True),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'members': _get_members(business),
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'priority_choices': Lead.Priority.choices,
    })


@login_required
@business_access_required
@require_POST
def lead_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    lead = _business_lead_or_404(business, pk)
    if lead.sales.exists():
        messages.error(request, 'Cannot delete a lead with associated sales.')
        return redirect('crm_lead_detail', pk=pk)
    lead.delete()
    messages.success(request, 'Lead deleted.')
    return redirect('crm_lead_list')


@login_required
@business_access_required
@require_POST
def lead_convert(request, pk):
    business = _require_business(request)
    lead = _business_lead_or_404(business, pk)
    if lead.is_converted:
        messages.warning(request, 'This lead has already been converted.')
        return redirect('crm_lead_detail', pk=pk)
    if not lead.contact_name and not lead.title and not lead.customer:
        messages.error(request, 'Lead must have a contact name or title before converting.')
        return redirect('crm_lead_detail', pk=pk)
    try:
        customer = convert_lead_to_customer(lead, request.user)
        messages.success(request, f'Lead converted to customer: {customer.full_name}')
        return redirect('crm_customer_detail', pk=customer.pk)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('crm_lead_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def lead_log_activity(request, pk):
    business = _require_business(request)
    lead = _business_lead_or_404(business, pk)
    p = request.POST
    LeadActivity.objects.create(
        lead=lead, business=business,
        activity_type=p.get('activity_type', 'NOTE'),
        subject=(p.get('subject') or p.get('title') or '').strip(),
        description=p.get('description', '').strip(),
        performed_by=request.user,
        activity_date=p.get('activity_date') or timezone.now(),
        next_followup_date=p.get('next_followup_date') or None,
    )
    messages.success(request, 'Activity logged.')
    return redirect('crm_lead_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def lead_update_stage(request):
    """AJAX endpoint for Kanban drag-and-drop."""
    business = _require_business(request)
    try:
        data = json.loads(request.body)
        lead_id = int(data.get('lead_id'))
        stage_id = data.get('stage_id')
    except (json.JSONDecodeError, ValueError, TypeError):
        return JsonResponse({'error': 'Invalid request'}, status=400)

    lead = get_object_or_404(Lead, pk=lead_id, business=business)
    if stage_id:
        stage = get_object_or_404(PipelineStage, pk=stage_id, business=business)
        old_stage_name = lead.stage.name if lead.stage else 'None'
        lead.stage = stage
        lead.save(update_fields=['stage'])
        LeadActivity.objects.create(
            lead=lead, business=business,
            activity_type='STAGE_CHANGE',
            subject='Stage Updated',
            description=f'Stage changed from "{old_stage_name}" to "{stage.name}" via Kanban.',
            performed_by=request.user,
        )
        return JsonResponse({'status': 'success', 'success': True, 'stage': stage.name})
    return JsonResponse({'error': 'No stage provided'}, status=400)


@login_required
@business_access_required
def lead_export_csv(request):
    business = _require_business(request)
    qs = Lead.objects.filter(business=business).select_related('stage', 'source', 'assigned_to')
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="leads.csv"'
    writer = csv.writer(response)
    writer.writerow(['Title', 'Contact', 'Phone', 'Email', 'Company', 'Stage', 'Source', 'Value', 'Priority', 'Assigned', 'Converted', 'Created'])
    for l in qs:
        writer.writerow([l.title, l.contact_name, l.phone_number, l.email, l.company_name,
                         l.stage.name if l.stage else '', l.source.name if l.source else '',
                         l.estimated_value, l.priority,
                         l.assigned_to.get_full_name() if l.assigned_to else '',
                         'Yes' if l.is_converted else 'No',
                         l.created_at.strftime('%Y-%m-%d')])
    return response


# ---------------------------------------------------------------------------
# Pipeline Stage Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def pipeline_stage_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    stages = PipelineStage.objects.filter(business=business).order_by('sort_order')
    return render(request, 'crm/pipeline_stages.html', {'stages': stages})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def pipeline_stage_create(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    if request.method == 'POST':
        p = request.POST
        try:
            prob = Decimal(p.get('probability', '50'))
        except (InvalidOperation, ValueError):
            prob = Decimal('50')
        PipelineStage.objects.get_or_create(
            business=business,
            name=p.get('name', '').strip(),
            defaults=dict(
                color=p.get('color', '#6366f1'),
                probability=prob,
                sort_order=int(p.get('sort_order', 99) or 99),
                is_won=p.get('is_won') == 'on',
                is_lost=p.get('is_lost') == 'on',
            )
        )
        messages.success(request, 'Stage created.')
        return redirect('crm_pipeline_stages')
    return render(request, 'crm/pipeline_stage_form.html', {'is_create': True})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def pipeline_stage_edit(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    stage = get_object_or_404(PipelineStage, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        stage.name = p.get('name', stage.name).strip()
        stage.color = p.get('color', stage.color)
        try:
            stage.probability = Decimal(p.get('probability', str(stage.probability)))
        except (InvalidOperation, ValueError):
            pass
        stage.sort_order = int(p.get('sort_order', stage.sort_order) or stage.sort_order)
        stage.is_won = p.get('is_won') == 'on'
        stage.is_lost = p.get('is_lost') == 'on'
        stage.is_active = p.get('is_active') == 'on'
        stage.save()
        messages.success(request, 'Stage updated.')
        return redirect('crm_pipeline_stages')
    return render(request, 'crm/pipeline_stage_form.html', {'is_create': False, 'stage': stage})


@login_required
@business_access_required
@require_POST
def pipeline_stage_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    stage = get_object_or_404(PipelineStage, pk=pk, business=business)
    if stage.leads.exists():
        messages.error(request, 'Cannot delete a stage that has leads. Reassign or deactivate instead.')
        return redirect('crm_pipeline_stages')
    stage.delete()
    messages.success(request, 'Stage deleted.')
    return redirect('crm_pipeline_stages')


# ---------------------------------------------------------------------------
# Products & Services
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def product_list(request):
    business = _require_business(request)
    qs = ProductService.objects.filter(business=business)
    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q) | Q(category__icontains=q))
    item_type = request.GET.get('type', '')
    if item_type:
        qs = qs.filter(item_type=item_type)
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    return render(request, 'crm/product_list.html', {'products': qs, 'q': q})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def product_create(request):
    business = _require_business(request)
    if request.method == 'POST':
        p = request.POST
        try:
            unit_price = Decimal(p.get('unit_price', '0') or '0')
            cost_price = Decimal(p.get('cost_price', '0') or '0')
            tax_rate = Decimal(p.get('tax_rate', '0') or '0')
        except (InvalidOperation, ValueError):
            unit_price = cost_price = tax_rate = Decimal('0')
        ProductService.objects.create(
            business=business,
            name=p.get('name', '').strip(),
            sku=p.get('sku', '').strip(),
            category=p.get('category', '').strip(),
            item_type=p.get('item_type', 'SERVICE'),
            description=p.get('description', '').strip(),
            unit_price=unit_price,
            cost_price=cost_price,
            tax_rate=tax_rate,
            status=p.get('status', 'ACTIVE'),
        )
        messages.success(request, 'Product/Service created.')
        return redirect('crm_product_list')
    return render(request, 'crm/product_form.html', {'is_create': True})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def product_edit(request, pk):
    business = _require_business(request)
    product = get_object_or_404(ProductService, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        product.name = p.get('name', product.name).strip()
        product.sku = p.get('sku', '').strip()
        product.category = p.get('category', '').strip()
        product.item_type = p.get('item_type', product.item_type)
        product.description = p.get('description', '').strip()
        try:
            product.unit_price = Decimal(p.get('unit_price', str(product.unit_price)))
            product.cost_price = Decimal(p.get('cost_price', str(product.cost_price)))
            product.tax_rate = Decimal(p.get('tax_rate', str(product.tax_rate)))
        except (InvalidOperation, ValueError):
            pass
        product.status = p.get('status', product.status)
        product.save()
        messages.success(request, 'Product/Service updated.')
        return redirect('crm_product_list')
    return render(request, 'crm/product_form.html', {'is_create': False, 'product': product})


@login_required
@business_access_required
@require_POST
def product_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    product = get_object_or_404(ProductService, pk=pk, business=business)
    if product.sale_items.exists() or product.leads.exists():
        messages.error(request, 'Cannot delete a product that is linked to sales or leads. Deactivate instead.')
        return redirect('crm_product_list')
    product.delete()
    messages.success(request, 'Product/Service deleted.')
    return redirect('crm_product_list')


@login_required
@business_access_required
@require_POST
def product_toggle_status(request, pk):
    business = _require_business(request)
    product = get_object_or_404(ProductService, pk=pk, business=business)
    product.status = 'INACTIVE' if product.status == 'ACTIVE' else 'ACTIVE'
    product.save(update_fields=['status'])
    messages.success(request, f'Product/Service is now {product.get_status_display()}.')
    return redirect('crm_product_list')


@login_required
@business_access_required
def product_export_csv(request):
    business = _require_business(request)
    qs = ProductService.objects.filter(business=business)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="products.csv"'
    writer = csv.writer(response)
    writer.writerow(['Name', 'SKU', 'Category', 'Type', 'Unit Price', 'Cost Price', 'Tax Rate', 'Status'])
    for p in qs:
        writer.writerow([p.name, p.sku, p.category, p.item_type, p.unit_price, p.cost_price, p.tax_rate, p.status])
    return response


# ---------------------------------------------------------------------------
# Sales Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def sale_list(request):
    business = _require_business(request)
    qs = Sale.objects.filter(business=business).select_related('customer', 'salesperson', 'lead')
    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(sale_number__icontains=q) | Q(customer__full_name__icontains=q))
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    employee = request.GET.get('employee', '')
    if employee:
        qs = qs.filter(salesperson_id=employee)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/sale_list.html', {
        'sales': qs, 'q': q, 'crm_settings': crm_settings,
        'members': _get_members(business),
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def sale_create(request):
    business = _require_business(request)
    if request.method == 'POST':
        p = request.POST
        customer_id = p.get('customer') or p.get('customer_id')
        if not customer_id:
            messages.error(request, 'Customer is required.')
            return redirect('crm_sale_create')
        customer = get_object_or_404(Customer, pk=customer_id, business=business)
        sale_number = generate_sale_number(business)
        try:
            discount = Decimal(p.get('discount_amount', '0') or '0')
            tax = Decimal(p.get('tax_amount', '0') or '0')
            paid = Decimal(p.get('paid_amount', '0') or '0')
        except (InvalidOperation, ValueError):
            discount = tax = paid = Decimal('0')
        with transaction.atomic():
            sale = Sale.objects.create(
                business=business,
                sale_number=sale_number,
                customer=customer,
                lead_id=p.get('lead') or None,
                sale_date=p.get('sale_date') or timezone.now().date(),
                salesperson_id=p.get('salesperson') or None,
                discount_amount=discount,
                tax_amount=tax,
                paid_amount=paid,
                payment_method=p.get('payment_method', ''),
                status=p.get('status', 'PENDING'),
                notes=p.get('notes', '').strip(),
                created_by=request.user,
            )
            # Save line items
            names = request.POST.getlist('item_name[]')
            quantities = request.POST.getlist('item_qty[]')
            prices = request.POST.getlist('item_price[]')
            discounts = request.POST.getlist('item_discount[]')
            taxes = request.POST.getlist('item_tax[]')
            product_ids = request.POST.getlist('item_product[]')
            for i, name in enumerate(names):
                name = name.strip()
                if not name:
                    continue
                try:
                    qty = Decimal(quantities[i] if i < len(quantities) else '1')
                    price = Decimal(prices[i] if i < len(prices) else '0')
                    disc = Decimal(discounts[i] if i < len(discounts) else '0')
                    tax_r = Decimal(taxes[i] if i < len(taxes) else '0')
                    prod_id = product_ids[i] if i < len(product_ids) else None
                except (InvalidOperation, ValueError, IndexError):
                    continue
                SaleItem.objects.create(
                    sale=sale,
                    product_id=prod_id or None,
                    name=name,
                    quantity=qty,
                    unit_price=price,
                    discount_rate=disc,
                    tax_rate=tax_r,
                )
            recalculate_sale(sale)
            # Auto-calculate commission on completion
            if sale.status == 'COMPLETED':
                calculate_commission_for_sale(sale)
        messages.success(request, f'Sale {sale_number} created.')
        return redirect('crm_sale_detail', pk=sale.pk)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/sale_form.html', {
        'is_create': True,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'leads': Lead.objects.filter(business=business, is_converted=False).order_by('-created_at')[:50],
        'members': _get_members(business),
        'payment_methods': Sale.PaymentMethod.choices,
        'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def sale_detail(request, pk):
    business = _require_business(request)
    sale = _business_sale_or_404(business, pk)
    items = sale.items.select_related('product')
    payments = Payment.objects.filter(business=business, sale=sale).order_by('-payment_date')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/sale_detail.html', {
        'sale': sale, 'items': items, 'payments': payments, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def sale_edit(request, pk):
    business = _require_business(request)
    sale = _business_sale_or_404(business, pk)
    if sale.status == 'COMPLETED':
        messages.error(request, 'Completed sales cannot be edited.')
        return redirect('crm_sale_detail', pk=pk)
    if request.method == 'POST':
        p = request.POST
        try:
            sale.discount_amount = Decimal(p.get('discount_amount', '0') or '0')
            sale.tax_amount = Decimal(p.get('tax_amount', '0') or '0')
        except (InvalidOperation, ValueError):
            pass
        sale.sale_date = p.get('sale_date') or sale.sale_date
        sale.salesperson_id = p.get('salesperson') or None
        sale.payment_method = p.get('payment_method', '')
        sale.notes = p.get('notes', '').strip()
        sale.save()
        recalculate_sale(sale)
        messages.success(request, 'Sale updated.')
        return redirect('crm_sale_detail', pk=pk)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/sale_form.html', {
        'is_create': False, 'sale': sale,
        'customers': Customer.objects.filter(business=business, status='ACTIVE'),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'members': _get_members(business),
        'payment_methods': Sale.PaymentMethod.choices,
        'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_POST
def sale_record_payment(request, pk):
    business = _require_business(request)
    sale = _business_sale_or_404(business, pk)
    p = request.POST
    idempotency_key = p.get('idempotency_key', '').strip()
    try:
        amount = validate_payment_data(p.get('amount', '0'), sale)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('crm_sale_detail', pk=pk)

    invoice = getattr(sale, 'invoice', None)
    try:
        payment = record_payment(
            sale=sale, invoice=invoice, amount=amount,
            method=p.get('payment_method') or p.get('method', 'CASH'),
            reference=p.get('transaction_reference', '').strip(),
            notes=p.get('notes', '').strip(),
            recorded_by=request.user,
            payment_date=p.get('payment_date') or None,
            idempotency_key=idempotency_key,
        )
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('crm_sale_detail', pk=pk)

    # Try to calculate commission if now completed
    sale.refresh_from_db()
    if sale.status == 'COMPLETED':
        calculate_commission_for_sale(sale)
    messages.success(request, f'Payment {payment.payment_number} recorded.')
    return redirect('crm_sale_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def sale_update_status(request, pk):
    business = _require_business(request)
    sale = _business_sale_or_404(business, pk)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    new_status = request.POST.get('status', '')
    allowed = [s[0] for s in Sale.Status.choices]
    if new_status not in allowed:
        messages.error(request, 'Invalid status.')
        return redirect('crm_sale_detail', pk=pk)
    # Protect completed financial records
    if sale.status == 'COMPLETED' and new_status not in ['CANCELLED']:
        messages.error(request, 'Only completed sales can be cancelled after completion.')
        return redirect('crm_sale_detail', pk=pk)
    sale.status = new_status
    sale.save(update_fields=['status'])
    if new_status == 'COMPLETED':
        calculate_commission_for_sale(sale)
    messages.success(request, f'Sale status updated to {sale.get_status_display()}.')
    return redirect('crm_sale_detail', pk=pk)


@login_required
@business_access_required
def sale_export_csv(request):
    business = _require_business(request)
    qs = Sale.objects.filter(business=business).select_related('customer', 'salesperson')
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="sales.csv"'
    writer = csv.writer(response)
    writer.writerow(['Sale #', 'Customer', 'Date', 'Total', 'Paid', 'Due', 'Status', 'Salesperson'])
    for s in qs:
        writer.writerow([s.sale_number, s.customer.full_name, s.sale_date,
                         s.total_amount, s.paid_amount, s.due_amount, s.status,
                         s.salesperson.get_full_name() if s.salesperson else ''])
    return response


# ---------------------------------------------------------------------------
# Quotation Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def quotation_list(request):
    business = _require_business(request)
    qs = Quotation.objects.filter(business=business).select_related('customer', 'lead')
    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(quotation_number__icontains=q) | Q(customer__full_name__icontains=q))
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/quotation_list.html', {
        'quotations': qs, 'q': q, 'crm_settings': crm_settings,
        'status_choices': Quotation.Status.choices,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def quotation_create(request):
    business = _require_business(request)
    if request.method == 'POST':
        p = request.POST
        customer_id = p.get('customer')
        if not customer_id:
            messages.error(request, 'Customer is required.')
            return redirect('crm_quotation_create')
        customer = get_object_or_404(Customer, pk=customer_id, business=business)
        q_number = generate_quotation_number(business)
        try:
            discount = Decimal(p.get('discount_amount', '0') or '0')
            tax = Decimal(p.get('tax_amount', '0') or '0')
        except (InvalidOperation, ValueError):
            discount = tax = Decimal('0')
        with transaction.atomic():
            quotation = Quotation.objects.create(
                business=business,
                quotation_number=q_number,
                customer=customer,
                lead_id=p.get('lead') or None,
                issue_date=p.get('issue_date') or timezone.now().date(),
                expiry_date=p.get('expiry_date') or None,
                discount_amount=discount,
                tax_amount=tax,
                terms=p.get('terms', '').strip(),
                notes=p.get('notes', '').strip(),
                status='DRAFT',
                created_by=request.user,
            )
            names = request.POST.getlist('item_name[]')
            quantities = request.POST.getlist('item_qty[]')
            prices = request.POST.getlist('item_price[]')
            discounts = request.POST.getlist('item_discount[]')
            taxes_r = request.POST.getlist('item_tax[]')
            product_ids = request.POST.getlist('item_product[]')
            for i, name in enumerate(names):
                name = name.strip()
                if not name:
                    continue
                try:
                    qty = Decimal(quantities[i] if i < len(quantities) else '1')
                    price = Decimal(prices[i] if i < len(prices) else '0')
                    disc = Decimal(discounts[i] if i < len(discounts) else '0')
                    tax_r = Decimal(taxes_r[i] if i < len(taxes_r) else '0')
                    prod_id = product_ids[i] if i < len(product_ids) else None
                except (InvalidOperation, ValueError, IndexError):
                    continue
                QuotationItem.objects.create(
                    quotation=quotation,
                    product_id=prod_id or None,
                    name=name, quantity=qty,
                    unit_price=price, discount_rate=disc, tax_rate=tax_r,
                )
            recalculate_quotation(quotation)
        messages.success(request, f'Quotation {q_number} created.')
        return redirect('crm_quotation_detail', pk=quotation.pk)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/quotation_form.html', {
        'is_create': True,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'leads': Lead.objects.filter(business=business, is_converted=False).order_by('-created_at')[:50],
        'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def quotation_detail(request, pk):
    business = _require_business(request)
    quotation = get_object_or_404(Quotation, pk=pk, business=business)
    items = quotation.items.select_related('product')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/quotation_detail.html', {
        'quotation': quotation, 'items': items, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def quotation_edit(request, pk):
    business = _require_business(request)
    quotation = get_object_or_404(Quotation, pk=pk, business=business)
    if quotation.status not in ('DRAFT', 'SENT'):
        messages.error(request, 'Only draft or sent quotations can be edited.')
        return redirect('crm_quotation_detail', pk=pk)
    if request.method == 'POST':
        p = request.POST
        quotation.expiry_date = p.get('expiry_date') or None
        try:
            quotation.discount_amount = Decimal(p.get('discount_amount', '0') or '0')
            quotation.tax_amount = Decimal(p.get('tax_amount', '0') or '0')
        except (InvalidOperation, ValueError):
            pass
        quotation.terms = p.get('terms', '').strip()
        quotation.notes = p.get('notes', '').strip()
        quotation.save()
        recalculate_quotation(quotation)
        messages.success(request, 'Quotation updated.')
        return redirect('crm_quotation_detail', pk=pk)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/quotation_form.html', {
        'is_create': False, 'quotation': quotation,
        'customers': Customer.objects.filter(business=business, status='ACTIVE'),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_POST
def quotation_update_status(request, pk):
    business = _require_business(request)
    quotation = get_object_or_404(Quotation, pk=pk, business=business)
    new_status = request.POST.get('status', '')
    allowed = [s[0] for s in Quotation.Status.choices]
    if new_status not in allowed:
        messages.error(request, 'Invalid status.')
        return redirect('crm_quotation_detail', pk=pk)
    quotation.status = new_status
    # Auto-expire if past expiry date
    if new_status == 'SENT' and quotation.expiry_date and quotation.expiry_date < timezone.now().date():
        quotation.status = 'EXPIRED'
    quotation.save(update_fields=['status'])
    messages.success(request, f'Quotation status updated to {quotation.get_status_display()}.')
    return redirect('crm_quotation_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def quotation_convert_to_sale(request, pk):
    """Convert quotation into a sale — marks quotation as ACCEPTED and creates sale."""
    business = _require_business(request)
    quotation = get_object_or_404(Quotation, pk=pk, business=business)
    if quotation.converted_to_sale:
        messages.warning(request, 'This quotation has already been converted to a sale.')
        return redirect('crm_sale_detail', pk=quotation.converted_to_sale.pk)
    with transaction.atomic():
        sale_number = generate_sale_number(business)
        sale = Sale.objects.create(
            business=business,
            sale_number=sale_number,
            customer=quotation.customer,
            lead=quotation.lead,
            sale_date=timezone.now().date(),
            discount_amount=quotation.discount_amount,
            tax_amount=quotation.tax_amount,
            status='PENDING',
            notes=f'Converted from quotation {quotation.quotation_number}',
            created_by=request.user,
        )
        for qi in quotation.items.all():
            SaleItem.objects.create(
                sale=sale,
                product=qi.product,
                name=qi.name,
                quantity=qi.quantity,
                unit_price=qi.unit_price,
                discount_rate=qi.discount_rate,
                tax_rate=qi.tax_rate,
            )
        recalculate_sale(sale)
        quotation.status = 'ACCEPTED'
        quotation.converted_to_sale = sale
        quotation.save(update_fields=['status', 'converted_to_sale'])
    messages.success(request, f'Sale {sale_number} created from quotation.')
    return redirect('crm_sale_detail', pk=sale.pk)


@login_required
@business_access_required
def quotation_pdf(request, pk):
    """Return a simple printable HTML for the quotation (PDF via browser print)."""
    business = _require_business(request)
    quotation = get_object_or_404(Quotation, pk=pk, business=business)
    items = quotation.items.select_related('product')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/quotation_pdf.html', {
        'quotation': quotation, 'items': items,
        'business': business, 'crm_settings': crm_settings,
    })


# ---------------------------------------------------------------------------
# Invoice Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def invoice_list(request):
    business = _require_business(request)
    qs = Invoice.objects.filter(business=business).select_related('customer', 'sale')
    q = request.GET.get('q', '')
    if q:
        qs = qs.filter(Q(invoice_number__icontains=q) | Q(customer__full_name__icontains=q))
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/invoice_list.html', {
        'invoices': qs, 'q': q, 'crm_settings': crm_settings,
        'status_choices': Invoice.Status.choices,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def invoice_create(request):
    business = _require_business(request)
    if request.method == 'POST':
        p = request.POST
        customer_id = p.get('customer')
        if not customer_id:
            messages.error(request, 'Customer is required.')
            return redirect('crm_invoice_create')
        customer = get_object_or_404(Customer, pk=customer_id, business=business)
        inv_number = generate_invoice_number(business)
        try:
            discount = Decimal(p.get('discount_amount', '0') or '0')
            tax = Decimal(p.get('tax_amount', '0') or '0')
        except (InvalidOperation, ValueError):
            discount = tax = Decimal('0')
        with transaction.atomic():
            sale_id = p.get('sale') or None
            invoice = Invoice.objects.create(
                business=business,
                invoice_number=inv_number,
                customer=customer,
                sale_id=sale_id,
                issue_date=p.get('issue_date') or timezone.now().date(),
                due_date=p.get('due_date') or None,
                discount_amount=discount,
                tax_amount=tax,
                terms=p.get('terms', '').strip(),
                notes=p.get('notes', '').strip(),
                status='DRAFT',
                created_by=request.user,
            )
            names = request.POST.getlist('item_name[]')
            quantities = request.POST.getlist('item_qty[]')
            prices = request.POST.getlist('item_price[]')
            discounts = request.POST.getlist('item_discount[]')
            taxes_r = request.POST.getlist('item_tax[]')
            product_ids = request.POST.getlist('item_product[]')
            for i, name in enumerate(names):
                name = name.strip()
                if not name:
                    continue
                try:
                    qty = Decimal(quantities[i] if i < len(quantities) else '1')
                    price = Decimal(prices[i] if i < len(prices) else '0')
                    disc = Decimal(discounts[i] if i < len(discounts) else '0')
                    tax_r = Decimal(taxes_r[i] if i < len(taxes_r) else '0')
                    prod_id = product_ids[i] if i < len(product_ids) else None
                except (InvalidOperation, ValueError, IndexError):
                    continue
                InvoiceItem.objects.create(
                    invoice=invoice, product_id=prod_id or None,
                    name=name, quantity=qty, unit_price=price,
                    discount_rate=disc, tax_rate=tax_r,
                )
            recalculate_invoice(invoice)
        messages.success(request, f'Invoice {inv_number} created.')
        return redirect('crm_invoice_detail', pk=invoice.pk)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/invoice_form.html', {
        'is_create': True,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'sales': Sale.objects.filter(business=business, status__in=['PENDING', 'PROCESSING']).order_by('-created_at')[:50],
        'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def invoice_detail(request, pk):
    business = _require_business(request)
    invoice = get_object_or_404(Invoice, pk=pk, business=business)
    items = invoice.items.select_related('product')
    payments = Payment.objects.filter(business=business, invoice=invoice).order_by('-payment_date')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/invoice_detail.html', {
        'invoice': invoice, 'items': items, 'payments': payments, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_POST
def invoice_record_payment(request, pk):
    business = _require_business(request)
    invoice = get_object_or_404(Invoice, pk=pk, business=business)
    if invoice.status in ('PAID', 'CANCELLED'):
        messages.error(request, 'Cannot record payment on a paid or cancelled invoice.')
        return redirect('crm_invoice_detail', pk=pk)
    p = request.POST
    try:
        amount = Decimal(p.get('amount', '0'))
    except (InvalidOperation, ValueError):
        messages.error(request, 'Invalid amount.')
        return redirect('crm_invoice_detail', pk=pk)
    if amount <= 0:
        messages.error(request, 'Payment amount must be positive.')
        return redirect('crm_invoice_detail', pk=pk)
    sale = invoice.sale
    if not sale:
        # Create a minimal payment directly on invoice
        pay_number = generate_payment_number(business)
        payment = Payment.objects.create(
            business=business,
            payment_number=pay_number,
            customer=invoice.customer,
            invoice=invoice,
            payment_date=p.get('payment_date') or timezone.now().date(),
            amount=amount,
            method=p.get('method', 'CASH'),
            transaction_reference=p.get('transaction_reference', '').strip(),
            notes=p.get('notes', '').strip(),
            recorded_by=request.user,
        )
        new_paid = invoice.paid_amount + amount
        new_due = max(Decimal('0.00'), invoice.total_amount - new_paid)
        invoice.paid_amount = new_paid
        invoice.due_amount = new_due
        invoice.update_status()
        invoice.save()
        messages.success(request, f'Payment {pay_number} recorded.')
    else:
        payment = record_payment(
            sale=sale, invoice=invoice, amount=amount,
            method=p.get('method', 'CASH'),
            reference=p.get('transaction_reference', '').strip(),
            notes=p.get('notes', '').strip(),
            recorded_by=request.user,
            payment_date=p.get('payment_date') or None,
        )
        messages.success(request, f'Payment {payment.payment_number} recorded.')
    return redirect('crm_invoice_detail', pk=pk)


@login_required
@business_access_required
def invoice_pdf(request, pk):
    business = _require_business(request)
    invoice = get_object_or_404(Invoice, pk=pk, business=business)
    items = invoice.items.select_related('product')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/invoice_pdf.html', {
        'invoice': invoice, 'items': items,
        'business': business, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
@require_POST
def invoice_cancel(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    invoice = get_object_or_404(Invoice, pk=pk, business=business)
    if not can_cancel_invoice(invoice) or invoice.paid_amount > 0:
        messages.error(request, 'Cannot cancel an invoice that has received payments or has been completed/cancelled.')
        return redirect('crm_invoice_detail', pk=pk)
    invoice.status = Invoice.Status.CANCELLED
    invoice.save(update_fields=['status'])
    messages.success(request, 'Invoice cancelled.')
    return redirect('crm_invoice_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def payment_reverse(request, pk):
    """Reverse a confirmed payment (full or partial). Business Admin only."""
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    payment = get_object_or_404(Payment, pk=pk, business=business)
    reason = request.POST.get('reason', '').strip()
    raw_amount = request.POST.get('amount', '').strip()
    amount = None
    if raw_amount:
        try:
            amount = Decimal(raw_amount)
        except Exception:
            messages.error(request, 'Invalid reversal amount provided.')
            if payment.sale_id:
                return redirect('crm_sale_detail', pk=payment.sale_id)
            return redirect('crm_customer_detail', pk=payment.customer_id)
    try:
        reverse_payment(payment, reason=reason, reversed_by=request.user, amount=amount)
        messages.success(request, f'Payment {payment.payment_number} reversed successfully.')
    except ValueError as e:
        messages.error(request, str(e))
    if payment.sale_id:
        return redirect('crm_sale_detail', pk=payment.sale_id)
    return redirect('crm_customer_detail', pk=payment.customer_id)


# ---------------------------------------------------------------------------
# Follow-up Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def followup_list(request):
    business = _require_business(request)
    today = timezone.now().date()
    status = request.GET.get('status', '')
    qs = FollowUp.objects.filter(business=business).select_related('customer', 'lead', 'assigned_to')
    if status:
        qs = qs.filter(status=status)
    employee = request.GET.get('employee', '')
    if employee:
        qs = qs.filter(assigned_to_id=employee)
    # Automatic missed marking
    FollowUp.objects.filter(
        business=business,
        status='PENDING',
        scheduled_date__lt=today,
    ).update(status='MISSED')
    today_followups = qs.filter(scheduled_date=today, status='PENDING')
    upcoming = qs.filter(scheduled_date__gt=today, status='PENDING').order_by('scheduled_date')
    overdue = qs.filter(status='MISSED').order_by('-scheduled_date')[:20]
    completed = qs.filter(status='COMPLETED').order_by('-completed_at')[:20]
    return render(request, 'crm/followup_list.html', {
        'today_followups': today_followups,
        'upcoming': upcoming,
        'overdue': overdue,
        'completed': completed,
        'members': _get_members(business),
        'status_filter': status,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def followup_create(request):
    business = _require_business(request)
    if request.method == 'POST':
        p = request.POST
        FollowUp.objects.create(
            business=business,
            title=p.get('title', '').strip(),
            customer_id=p.get('customer') or None,
            lead_id=p.get('lead') or None,
            assigned_to_id=p.get('assigned_to') or None,
            followup_type=p.get('followup_type', 'CALL'),
            scheduled_date=p.get('scheduled_date'),
            scheduled_time=p.get('scheduled_time') or None,
            description=p.get('description', '').strip(),
            priority=p.get('priority', 'MEDIUM'),
            created_by=request.user,
        )
        messages.success(request, 'Follow-up scheduled.')
        return redirect('crm_followup_list')
    return render(request, 'crm/followup_form.html', {
        'is_create': True,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'leads': Lead.objects.filter(business=business, is_converted=False).order_by('-created_at')[:50],
        'members': _get_members(business),
        'followup_types': FollowUp.FollowUpType.choices,
        'priority_choices': FollowUp.Priority.choices,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def followup_edit(request, pk):
    business = _require_business(request)
    followup = get_object_or_404(FollowUp, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        followup.title = p.get('title', followup.title).strip()
        followup.customer_id = p.get('customer') or None
        followup.lead_id = p.get('lead') or None
        followup.assigned_to_id = p.get('assigned_to') or None
        followup.followup_type = p.get('followup_type', followup.followup_type)
        followup.scheduled_date = p.get('scheduled_date', followup.scheduled_date)
        followup.scheduled_time = p.get('scheduled_time') or None
        followup.description = p.get('description', '').strip()
        followup.priority = p.get('priority', followup.priority)
        followup.save()
        messages.success(request, 'Follow-up updated.')
        return redirect('crm_followup_list')
    return render(request, 'crm/followup_form.html', {
        'is_create': False, 'followup': followup,
        'customers': Customer.objects.filter(business=business, status='ACTIVE').order_by('full_name'),
        'leads': Lead.objects.filter(business=business, is_converted=False).order_by('-created_at')[:50],
        'members': _get_members(business),
        'followup_types': FollowUp.FollowUpType.choices,
        'priority_choices': FollowUp.Priority.choices,
    })


@login_required
@business_access_required
@require_POST
def followup_complete(request, pk):
    business = _require_business(request)
    followup = get_object_or_404(FollowUp, pk=pk, business=business)
    followup.status = 'COMPLETED'
    followup.completed_at = timezone.now()
    followup.completion_notes = request.POST.get('completion_notes', '').strip()
    followup.save(update_fields=['status', 'completed_at', 'completion_notes'])
    messages.success(request, 'Follow-up marked as completed.')
    return redirect('crm_followup_list')


@login_required
@business_access_required
@require_POST
def followup_cancel(request, pk):
    business = _require_business(request)
    followup = get_object_or_404(FollowUp, pk=pk, business=business)
    followup.status = 'CANCELLED'
    followup.save(update_fields=['status'])
    messages.success(request, 'Follow-up cancelled.')
    return redirect('crm_followup_list')


# ---------------------------------------------------------------------------
# Employee Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def employee_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    members = _get_members(business).select_related()
    employee_data = []
    for member in members:
        mem = BusinessMembership.objects.filter(business=business, user=member).first()
        leads_count = Lead.objects.filter(business=business, assigned_to=member).count()
        sales_total = Sale.objects.filter(
            business=business, salesperson=member, status__in=['COMPLETED', 'PROCESSING']
        ).aggregate(total=Sum('total_amount'))['total'] or Decimal('0')
        followup_completion = FollowUp.objects.filter(
            business=business, assigned_to=member
        ).aggregate(
            total=Count('id'),
            completed=Count('id', filter=Q(status='COMPLETED')),
        )
        employee_data.append({
            'user': member,
            'role': mem.get_role_display() if mem else '',
            'leads_count': leads_count,
            'sales_total': sales_total,
            'followup_total': followup_completion['total'],
            'followup_completed': followup_completion['completed'],
        })
    return render(request, 'crm/employee_list.html', {'employees': employee_data})


@login_required
@business_access_required
def employee_detail(request, user_id):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    employee = get_object_or_404(User, pk=user_id)
    # Verify they are a member of this business
    if not BusinessMembership.objects.filter(business=business, user=employee, status='ACTIVE').exists():
        raise Http404
    leads = Lead.objects.filter(business=business, assigned_to=employee).select_related('stage').order_by('-created_at')[:20]
    sales = Sale.objects.filter(business=business, salesperson=employee).order_by('-sale_date')[:20]
    commissions = CommissionRecord.objects.filter(business=business, employee=employee).order_by('-created_at')[:20]
    today = timezone.now().date()
    month_start = today.replace(day=1)
    target = SalesTarget.objects.filter(
        business=business, employee=employee,
        period='MONTHLY', year=today.year, month=today.month
    ).first()
    achieved = Sale.objects.filter(
        business=business, salesperson=employee,
        status__in=['COMPLETED', 'PROCESSING'],
        sale_date__gte=month_start,
    ).aggregate(total=Sum('total_amount'))['total'] or Decimal('0')
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/employee_detail.html', {
        'employee': employee,
        'leads': leads,
        'sales': sales,
        'commissions': commissions,
        'target': target,
        'achieved': achieved,
        'crm_settings': crm_settings,
    })


# ---------------------------------------------------------------------------
# Sales Targets
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def sales_target_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    targets = SalesTarget.objects.filter(business=business).select_related('employee', 'created_by').order_by('-year', '-month')
    return render(request, 'crm/target_list.html', {'targets': targets})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def sales_target_create(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    if request.method == 'POST':
        p = request.POST
        try:
            target_amount = Decimal(p.get('target_amount', '0'))
        except (InvalidOperation, ValueError):
            target_amount = Decimal('0')
        SalesTarget.objects.create(
            business=business,
            employee_id=p.get('employee'),
            period=p.get('period', 'MONTHLY'),
            year=int(p.get('year', timezone.now().year)),
            month=int(p.get('month') or 0) or None,
            quarter=int(p.get('quarter') or 0) or None,
            target_amount=target_amount,
            created_by=request.user,
        )
        messages.success(request, 'Sales target created.')
        return redirect('crm_target_list')
    return render(request, 'crm/target_form.html', {
        'is_create': True,
        'members': _get_members(business),
        'period_choices': SalesTarget.Period.choices,
        'current_year': timezone.now().year,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def sales_target_edit(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    target = get_object_or_404(SalesTarget, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        try:
            target.target_amount = Decimal(p.get('target_amount', str(target.target_amount)))
        except (InvalidOperation, ValueError):
            pass
        target.year = int(p.get('year', target.year))
        target.month = int(p.get('month') or 0) or None
        target.quarter = int(p.get('quarter') or 0) or None
        target.save()
        messages.success(request, 'Target updated.')
        return redirect('crm_target_list')
    return render(request, 'crm/target_form.html', {
        'is_create': False, 'target': target,
        'members': _get_members(business),
        'period_choices': SalesTarget.Period.choices,
        'current_year': timezone.now().year,
    })


@login_required
@business_access_required
@require_POST
def sales_target_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    target = get_object_or_404(SalesTarget, pk=pk, business=business)
    target.delete()
    messages.success(request, 'Target deleted.')
    return redirect('crm_target_list')


# ---------------------------------------------------------------------------
# Commission Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def commission_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    qs = CommissionRecord.objects.filter(business=business).select_related('employee', 'sale')
    employee = request.GET.get('employee', '')
    if employee:
        qs = qs.filter(employee_id=employee)
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/commission_list.html', {
        'commissions': qs,
        'members': _get_members(business),
        'crm_settings': crm_settings,
        'status_choices': CommissionRecord.Status.choices,
    })


@login_required
@business_access_required
def commission_rule_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    rules = CommissionRule.objects.filter(business=business).select_related('employee', 'product')
    return render(request, 'crm/commission_rules.html', {'rules': rules})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def commission_rule_create(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    if request.method == 'POST':
        p = request.POST
        try:
            rate = Decimal(p.get('rate', '5'))
        except (InvalidOperation, ValueError):
            rate = Decimal('5')
        CommissionRule.objects.create(
            business=business,
            employee_id=p.get('employee') or None,
            product_id=p.get('product') or None,
            commission_type=p.get('commission_type', 'PERCENTAGE'),
            rate=rate,
        )
        messages.success(request, 'Commission rule created.')
        return redirect('crm_commission_rules')
    return render(request, 'crm/commission_rule_form.html', {
        'is_create': True,
        'members': _get_members(business),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'type_choices': CommissionRule.CommissionType.choices,
    })


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def commission_rule_edit(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    rule = get_object_or_404(CommissionRule, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        rule.employee_id = p.get('employee') or None
        rule.product_id = p.get('product') or None
        rule.commission_type = p.get('commission_type', rule.commission_type)
        try:
            rule.rate = Decimal(p.get('rate', str(rule.rate)))
        except (InvalidOperation, ValueError):
            pass
        rule.is_active = p.get('is_active') == 'on'
        rule.save()
        messages.success(request, 'Commission rule updated.')
        return redirect('crm_commission_rules')
    return render(request, 'crm/commission_rule_form.html', {
        'is_create': False, 'rule': rule,
        'members': _get_members(business),
        'products': ProductService.objects.filter(business=business, status='ACTIVE'),
        'type_choices': CommissionRule.CommissionType.choices,
    })


@login_required
@business_access_required
@require_POST
def commission_approve(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    record = get_object_or_404(CommissionRecord, pk=pk, business=business)
    new_status = request.POST.get('status', 'APPROVED')
    try:
        transition_commission_status(record, new_status, performed_by=request.user)
        messages.success(request, f'Commission {record.status}.')
    except ValueError as e:
        messages.error(request, str(e))
    return redirect('crm_commission_list')


# ---------------------------------------------------------------------------
# Lead Source Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def lead_source_list(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    sources = LeadSource.objects.filter(business=business).order_by('sort_order')
    return render(request, 'crm/lead_source_list.html', {'sources': sources})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def lead_source_create(request):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    if request.method == 'POST':
        p = request.POST
        LeadSource.objects.get_or_create(
            business=business, name=p.get('name', '').strip(),
            defaults=dict(icon=p.get('icon', '').strip(), sort_order=int(p.get('sort_order', 99) or 99))
        )
        messages.success(request, 'Lead source added.')
        return redirect('crm_lead_sources')
    return render(request, 'crm/lead_source_form.html', {'is_create': True})


@login_required
@business_access_required
@require_http_methods(['GET', 'POST'])
def lead_source_edit(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    source = get_object_or_404(LeadSource, pk=pk, business=business)
    if request.method == 'POST':
        p = request.POST
        source.name = p.get('name', source.name).strip()
        source.icon = p.get('icon', '').strip()
        source.sort_order = int(p.get('sort_order', source.sort_order) or source.sort_order)
        source.is_active = p.get('is_active') == 'on'
        source.save()
        messages.success(request, 'Lead source updated.')
        return redirect('crm_lead_sources')
    return render(request, 'crm/lead_source_form.html', {'is_create': False, 'source': source})


@login_required
@business_access_required
@require_POST
def lead_source_delete(request, pk):
    business = _require_business(request)
    if not _is_admin(request, business):
        return HttpResponseForbidden()
    source = get_object_or_404(LeadSource, pk=pk, business=business)
    if source.leads.exists() or source.customers.exists():
        messages.error(request, 'Cannot delete a source that is used by leads or customers.')
        return redirect('crm_lead_sources')
    source.delete()
    messages.success(request, 'Lead source deleted.')
    return redirect('crm_lead_sources')


# ---------------------------------------------------------------------------
# Reports & Analytics
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def crm_reports(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    return render(request, 'crm/reports.html', {'crm_settings': crm_settings})


@login_required
@business_access_required
def report_sales(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    today = timezone.now().date()
    date_from = request.GET.get('from', str(today.replace(day=1)))
    date_to = request.GET.get('to', str(today))
    employee = request.GET.get('employee', '')
    qs = Sale.objects.filter(
        business=business,
        sale_date__gte=date_from,
        sale_date__lte=date_to,
    ).select_related('customer', 'salesperson')
    if employee:
        qs = qs.filter(salesperson_id=employee)
    summary = qs.aggregate(
        total_sales=Count('id'),
        gross_revenue=Sum('total_amount'),
        total_paid=Sum('paid_amount'),
        total_due=Sum('due_amount'),
    )
    # By status
    by_status = qs.values('status').annotate(count=Count('id'), amount=Sum('total_amount'))
    # By date
    by_date = (
        qs.filter(status__in=['COMPLETED', 'PROCESSING'])
        .values('sale_date').annotate(revenue=Sum('total_amount'))
        .order_by('sale_date')
    )
    return render(request, 'crm/report_sales.html', {
        'sales': qs, 'summary': summary,
        'by_status': by_status, 'by_date': list(by_date),
        'date_from': date_from, 'date_to': date_to,
        'crm_settings': crm_settings, 'members': _get_members(business),
    })


@login_required
@business_access_required
def report_leads(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    today = timezone.now().date()
    date_from = request.GET.get('from', str(today.replace(day=1)))
    date_to = request.GET.get('to', str(today))
    qs = Lead.objects.filter(business=business, created_at__date__gte=date_from, created_at__date__lte=date_to)
    total = qs.count()
    converted = qs.filter(is_converted=True).count()
    conversion_rate = round((converted / total * 100) if total else 0, 1)
    by_stage = qs.values('stage__name').annotate(count=Count('id'), value=Sum('estimated_value'))
    by_source = qs.values('source__name').annotate(count=Count('id'))
    return render(request, 'crm/report_leads.html', {
        'total': total, 'converted': converted, 'conversion_rate': conversion_rate,
        'by_stage': by_stage, 'by_source': by_source,
        'date_from': date_from, 'date_to': date_to, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def report_customers(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    today = timezone.now().date()
    date_from = request.GET.get('from', str(today.replace(day=1)))
    date_to = request.GET.get('to', str(today))
    qs = Customer.objects.filter(business=business, created_at__date__gte=date_from, created_at__date__lte=date_to)
    total = qs.count()
    by_category = qs.values('category').annotate(count=Count('id'))
    by_status = qs.values('status').annotate(count=Count('id'))
    top_customers = Customer.objects.filter(business=business).annotate(
        total_sales=Sum('sales__total_amount', filter=Q(sales__status__in=['COMPLETED', 'PROCESSING']))
    ).order_by('-total_sales')[:10]
    return render(request, 'crm/report_customers.html', {
        'total': total, 'by_category': by_category, 'by_status': by_status,
        'top_customers': top_customers,
        'date_from': date_from, 'date_to': date_to, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def report_employees(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    today = timezone.now().date()
    month_start = today.replace(day=1)
    members = _get_members(business)
    employee_stats = []
    for member in members:
        leads = Lead.objects.filter(business=business, assigned_to=member).count()
        sales_total = Sale.objects.filter(
            business=business, salesperson=member,
            status__in=['COMPLETED', 'PROCESSING'],
            sale_date__gte=month_start,
        ).aggregate(total=Sum('total_amount'))['total'] or Decimal('0')
        followup_data = FollowUp.objects.filter(business=business, assigned_to=member).aggregate(
            total=Count('id'), completed=Count('id', filter=Q(status='COMPLETED'))
        )
        target = SalesTarget.objects.filter(
            business=business, employee=member,
            period='MONTHLY', year=today.year, month=today.month,
        ).first()
        commission_total = CommissionRecord.objects.filter(
            business=business, employee=member, status__in=['APPROVED', 'PAID']
        ).aggregate(total=Sum('commission_amount'))['total'] or Decimal('0')
        employee_stats.append({
            'user': member,
            'leads_count': leads,
            'monthly_sales': sales_total,
            'target': target,
            'followup_total': followup_data['total'],
            'followup_completed': followup_data['completed'],
            'commission_total': commission_total,
        })
    return render(request, 'crm/report_employees.html', {
        'employee_stats': employee_stats, 'crm_settings': crm_settings,
    })


@login_required
@business_access_required
def report_payments(request):
    business = _require_business(request)
    crm_settings, _ = CRMSettings.objects.get_or_create(business=business)
    today = timezone.now().date()
    date_from = request.GET.get('from', str(today.replace(day=1)))
    date_to = request.GET.get('to', str(today))
    qs = Payment.objects.filter(
        business=business,
        payment_date__gte=date_from,
        payment_date__lte=date_to,
        status='CONFIRMED',
    ).select_related('customer')
    summary = qs.aggregate(total=Sum('amount'), count=Count('id'))
    by_method = qs.values('method').annotate(total=Sum('amount'), count=Count('id'))
    outstanding = Invoice.objects.filter(
        business=business, status__in=['ISSUED', 'PARTIALLY_PAID', 'OVERDUE']
    ).aggregate(due=Sum('due_amount'))['due'] or Decimal('0')
    return render(request, 'crm/report_payments.html', {
        'payments': qs, 'summary': summary, 'by_method': by_method,
        'outstanding': outstanding,
        'date_from': date_from, 'date_to': date_to, 'crm_settings': crm_settings,
    })
