import csv
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from .models import Contact
from .forms import ContactForm


@login_required
@business_access_required
def contact_list_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    queryset = Contact.objects.filter(business=business)

    # Search filter
    search_query = request.GET.get('q', '').strip()
    if search_query:
        queryset = queryset.filter(
            Q(full_name__icontains=search_query) |
            Q(email__icontains=search_query) |
            Q(phone_number__icontains=search_query) |
            Q(tags__icontains=search_query)
        )

    # Status filter
    status_filter = request.GET.get('status', '').strip()
    if status_filter in dict(Contact.Status.choices):
        queryset = queryset.filter(status=status_filter)

    # Source filter
    source_filter = request.GET.get('source', '').strip()
    if source_filter in dict(Contact.Source.choices):
        queryset = queryset.filter(source=source_filter)

    paginator = Paginator(queryset, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Summary counts
    total_count = Contact.objects.filter(business=business).count()
    lead_count = Contact.objects.filter(business=business, status=Contact.Status.LEAD).count()
    customer_count = Contact.objects.filter(business=business, status=Contact.Status.CUSTOMER).count()

    context = {
        'business': business,
        'page_obj': page_obj,
        'search_query': search_query,
        'status_filter': status_filter,
        'source_filter': source_filter,
        'status_choices': Contact.Status.choices,
        'source_choices': Contact.Source.choices,
        'total_count': total_count,
        'lead_count': lead_count,
        'customer_count': customer_count,
    }
    return render(request, 'contacts/contact_list.html', context)


@login_required
@business_access_required
def contact_create_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    if request.method == 'POST':
        form = ContactForm(request.POST, request.FILES)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.business = business
            contact.save()
            messages.success(request, f'Contact "{contact.full_name}" created successfully.')
            return redirect('contact_detail', pk=contact.pk)
    else:
        form = ContactForm()

    return render(request, 'contacts/contact_form.html', {
        'business': business,
        'form': form,
        'title': 'Add New Contact',
        'is_create': True,
    })


@login_required
@business_access_required
def contact_detail_view(request, pk):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    contact = get_object_or_404(Contact, pk=pk, business=business)
    return render(request, 'contacts/contact_detail.html', {
        'business': business,
        'contact': contact,
    })


@login_required
@business_access_required
def contact_update_view(request, pk):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    contact = get_object_or_404(Contact, pk=pk, business=business)

    if request.method == 'POST':
        form = ContactForm(request.POST, request.FILES, instance=contact)
        if form.is_valid():
            form.save()
            messages.success(request, f'Contact "{contact.full_name}" updated successfully.')
            return redirect('contact_detail', pk=contact.pk)
    else:
        form = ContactForm(instance=contact)

    return render(request, 'contacts/contact_form.html', {
        'business': business,
        'form': form,
        'contact': contact,
        'title': f'Edit Contact — {contact.full_name}',
        'is_create': False,
    })


@login_required
@business_access_required
def contact_delete_view(request, pk):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    contact = get_object_or_404(Contact, pk=pk, business=business)

    if request.method == 'POST':
        name = contact.full_name
        contact.delete()
        messages.success(request, f'Contact "{name}" has been deleted.')
        return redirect('contact_list')

    return render(request, 'contacts/contact_confirm_delete.html', {
        'business': business,
        'contact': contact,
    })


@login_required
@business_access_required
def contact_export_csv_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{business.slug}_contacts.csv"'

    writer = csv.writer(response)
    writer.writerow(['Full Name', 'Email', 'Phone Number', 'Source', 'Status', 'Tags', 'Notes', 'Created At'])

    contacts = Contact.objects.filter(business=business).order_by('-created_at')
    for c in contacts:
        writer.writerow([
            c.full_name,
            c.email,
            c.phone_number,
            c.get_source_display(),
            c.get_status_display(),
            c.tags,
            c.notes,
            c.created_at.strftime('%Y-%m-%d %H:%M:%S'),
        ])

    return response
