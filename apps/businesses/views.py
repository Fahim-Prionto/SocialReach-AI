import json
from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.notifications.models import Notification
from .forms import BusinessProfileForm, BusinessSettingsForm


@login_required
def business_select_view(request):
    """Allow users to select which business to work in."""
    memberships = (
        BusinessMembership.objects.filter(
            user=request.user,
            status=BusinessMembership.Status.ACTIVE,
        )
        .select_related('business')
    )
    memberships = [m for m in memberships if m.business.is_active]

    if len(memberships) == 1:
        request.session['current_business_id'] = memberships[0].business.id
        return redirect('business_dashboard')

    if len(memberships) == 0:
        return render(request, 'business/no_business.html', {
            'message': 'You are not a member of any active business.',
        })

    return render(request, 'business/business_select.html', {
        'memberships': memberships,
    })


@login_required
@require_POST
def business_set_view(request, business_id):
    """Set the current business in the session (POST only)."""
    try:
        BusinessMembership.objects.get(
            user=request.user,
            business_id=business_id,
            status=BusinessMembership.Status.ACTIVE,
        )
    except BusinessMembership.DoesNotExist:
        return redirect('business_select')

    request.session['current_business_id'] = business_id
    return redirect('business_dashboard')


@login_required
@business_access_required
def business_dashboard_view(request):
    """Main dashboard for business users."""
    current_business = get_current_business(request)

    if current_business is None:
        return redirect('business_select')

    if current_business.status == Business.Status.PENDING:
        return redirect('business_pending')

    if (
        current_business.status in (Business.Status.REJECTED, Business.Status.SUSPENDED)
        or not current_business.is_active
    ):
        return render(request, 'business/access_denied.html', {
            'business': current_business,
        })

    membership = BusinessMembership.objects.filter(
        business=current_business,
        user=request.user,
        status=BusinessMembership.Status.ACTIVE,
    ).first()

    # 1. Eight Core Summary Metrics
    total_contacts = Contact.objects.filter(business=current_business).count()
    total_leads = Contact.objects.filter(business=current_business, status=Contact.Status.LEAD).count()
    total_team_members = BusinessMembership.objects.filter(business=current_business, status=BusinessMembership.Status.ACTIVE).count()
    total_conversations = 0
    unread_conversations = 0
    active_campaigns = 0
    ai_messages_used = 0
    connected_channels = 0

    # 2. Chart.js Datasets (Last 7 Days)
    today = timezone.now().date()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    chart_days_labels = [d.strftime('%a, %b %d') for d in days]

    # Contact growth calculation for last 7 days
    contact_growth_data = []
    for d in days:
        cnt = Contact.objects.filter(business=current_business, created_at__date__lte=d).count()
        contact_growth_data.append(cnt)

    # Conversations Overview (7 days placeholder)
    conversations_7d = [0] * 7
    incoming_msgs_7d = [0] * 7
    outgoing_msgs_7d = [0] * 7

    # Conversation Status Distribution
    status_distribution = {
        'Open': 0,
        'Pending': 0,
        'Resolved': 0,
    }

    # AI vs Human Response Distribution
    ai_vs_human = {
        'AI Agent': 0,
        'Human Team': 0,
    }

    # 3. Recent Activity Lists
    recent_contacts = Contact.objects.filter(business=current_business).order_by('-created_at')[:5]
    recent_memberships = BusinessMembership.objects.filter(business=current_business).select_related('user').order_by('-joined_at', '-created_at')[:5]
    recent_notifications = Notification.objects.filter(business=current_business, recipient=request.user).order_by('-created_at')[:5]

    context = {
        'business': current_business,
        'membership': membership,
        # Summary metrics
        'total_contacts': total_contacts,
        'total_conversations': total_conversations,
        'unread_conversations': unread_conversations,
        'total_leads': total_leads,
        'active_campaigns': active_campaigns,
        'ai_messages_used': ai_messages_used,
        'total_team_members': total_team_members,
        'connected_channels': connected_channels,
        # Charts JSON
        'chart_days_labels_json': json.dumps(chart_days_labels),
        'conversations_7d_json': json.dumps(conversations_7d),
        'incoming_msgs_7d_json': json.dumps(incoming_msgs_7d),
        'outgoing_msgs_7d_json': json.dumps(outgoing_msgs_7d),
        'contact_growth_data_json': json.dumps(contact_growth_data),
        'status_dist_labels_json': json.dumps(list(status_distribution.keys())),
        'status_dist_data_json': json.dumps(list(status_distribution.values())),
        'ai_human_labels_json': json.dumps(list(ai_vs_human.keys())),
        'ai_human_data_json': json.dumps(list(ai_vs_human.values())),
        # Activity
        'recent_contacts': recent_contacts,
        'recent_memberships': recent_memberships,
        'recent_notifications': recent_notifications,
    }

    return render(request, 'business/dashboard.html', context)


@login_required
def business_pending_view(request):
    """Shown while the user's business is awaiting approval."""
    business = Business.objects.filter(
        owner=request.user,
        status=Business.Status.PENDING,
    ).first()

    if business is None:
        membership = BusinessMembership.objects.filter(
            user=request.user,
            business__status=Business.Status.PENDING,
        ).select_related('business').first()
        if membership:
            business = membership.business

    return render(request, 'business/pending.html', {
        'business': business,
    })


@login_required
@business_access_required
def business_profile_view(request):
    """View and update business profile (Business Admin only)."""
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    # Security: only Business Admin or Owner can edit profile
    is_admin = (
        request.user.is_super_admin or
        business.owner_id == request.user.id or
        BusinessMembership.objects.filter(
            business=business,
            user=request.user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        ).exists()
    )

    if not is_admin:
        messages.error(request, "Only Business Admins can modify the business profile.")
        return redirect('business_dashboard')

    if request.method == 'POST':
        form = BusinessProfileForm(request.POST, request.FILES, instance=business)
        if form.is_valid():
            # Security: ensure owner cannot be altered via profile form
            updated_business = form.save(commit=False)
            updated_business.owner = business.owner
            updated_business.save()
            messages.success(request, f'Business profile for "{business.name}" updated successfully.')
            return redirect('business_profile')
    else:
        form = BusinessProfileForm(instance=business)

    return render(request, 'business/profile.html', {
        'business': business,
        'form': form,
    })


@login_required
@business_access_required
def business_settings_view(request):
    """View and update business settings (Business Admin only)."""
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    is_admin = (
        request.user.is_super_admin or
        business.owner_id == request.user.id or
        BusinessMembership.objects.filter(
            business=business,
            user=request.user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        ).exists()
    )

    if not is_admin:
        messages.error(request, "Only Business Admins can modify business settings.")
        return redirect('business_dashboard')

    if request.method == 'POST':
        form = BusinessSettingsForm(request.POST, instance=business)
        if form.is_valid():
            form.save()
            messages.success(request, 'Business settings updated successfully.')
            return redirect('business_settings')
    else:
        form = BusinessSettingsForm(instance=business)

    return render(request, 'business/settings.html', {
        'business': business,
        'form': form,
    })


# ---------------------------------------------------------------------------
# Reusable Functional Placeholders for Sidebar Modules
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def crm_leads_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')
    leads = Contact.objects.filter(business=business, status=Contact.Status.LEAD)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'CRM & Leads Pipeline',
        'icon': 'fa-solid fa-users-viewfinder',
        'badge': f'{leads.count()} Active Leads',
        'description': 'Track and convert high-intent customer leads from WhatsApp, social media, and web channels.',
        'action_url': 'contact_list',
        'action_text': 'View All Contacts',
        'features': [
            'Automated Lead Qualification & Tagging',
            'Lead Scoring & Stage Progression',
            'Omnichannel Conversation History',
            'Deal Pipeline & Revenue Tracking',
        ],
    })


@login_required
@business_access_required
def ai_assistant_view(request):
    from apps.ai_assistant.views import ai_settings_view
    return ai_settings_view(request)


@login_required
@business_access_required
def knowledge_base_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Knowledge Base & Vector Store',
        'icon': 'fa-solid fa-brain',
        'badge': 'Ready to Train',
        'description': 'Upload business documents, product catalogs, service menus, and FAQs for your AI Copilot to reference.',
        'features': [
            'Instant PDF, DOCX, and Website Scraping',
            'Vector Embedding & Semantic Search',
            'Product Inventory & Pricing Sync',
            'Citations & Source Verifications',
        ],
    })


@login_required
@business_access_required
def automation_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Automation & Flow Builder',
        'icon': 'fa-solid fa-wand-magic-sparkles',
        'badge': 'Workflows',
        'description': 'Build visual decision trees, message triggers, webhook responders, and automated drip sequences.',
        'features': [
            'Visual Drag-and-Drop Workflow Canvas',
            'Keyword Triggers & Event Webhooks',
            'Conditional Routing & Time Delays',
            'CRM & Third-Party App Integrations',
        ],
    })


@login_required
@business_access_required
def campaigns_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Marketing Campaigns',
        'icon': 'fa-solid fa-bullhorn',
        'badge': 'Omnichannel Broadcasts',
        'description': 'Send personalized broadcast campaigns and announcements over WhatsApp, Messenger, and SMS.',
        'features': [
            'WhatsApp Official Template Messaging',
            'Smart Audience Segmentation & Filters',
            'Delivery, Read & Click Rate Analytics',
            'Compliance with Opt-In / Anti-Spam Guidelines',
        ],
    })


@login_required
@business_access_required
def content_studio_view(request):
    return redirect('business_content_studio')


@login_required
@business_access_required
def scheduler_view(request):
    return redirect('content_studio_calendar')


@login_required
@business_access_required
def analytics_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Analytics & Business Intelligence',
        'icon': 'fa-solid fa-chart-line',
        'badge': 'Reports Ready',
        'description': 'In-depth performance metrics, customer response times, agent efficiency, and campaign ROI.',
        'features': [
            'Agent First-Response & Resolution Times',
            'Channel Volume Trends & Peak Hours',
            'Customer Satisfaction (CSAT) Scoring',
            'Custom Exportable PDF / Excel Reports',
        ],
    })


@login_required
@business_access_required
def integrations_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Channel Integrations',
        'icon': 'fa-solid fa-plug',
        'badge': 'Connect Channels',
        'description': 'Connect official WhatsApp Cloud API, Facebook Messenger, Instagram DM, Telegram, and Web Chat.',
        'features': [
            'Meta Verified WhatsApp Cloud API',
            'Facebook Pages & Instagram Professional',
            'Embeddable Live Chat Website Widget',
            'Zapier, Make, and Custom REST Webhooks',
        ],
    })


@login_required
@business_access_required
def help_support_view(request):
    business = get_current_business(request)
    return render(request, 'business/module_placeholder.html', {
        'business': business,
        'title': 'Help & Support Center',
        'icon': 'fa-solid fa-circle-question',
        'badge': '24/7 Documentation',
        'description': 'Browse getting-started tutorials, API references, best practices, or contact our support team.',
        'features': [
            'Interactive Setup & Onboarding Guides',
            'API Documentation & Code Samples',
            'Direct Support Ticket Management',
            'Video Walkthroughs & Community Forum',
        ],
    })
