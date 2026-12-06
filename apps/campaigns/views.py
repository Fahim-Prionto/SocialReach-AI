"""Views for SocialReach AI Campaign Management module."""
from __future__ import annotations

import json
import os
from decimal import Decimal
from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, HttpResponse, HttpResponseForbidden, JsonResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.campaigns.models import (
    Campaign, CampaignAttachment, CampaignRecipient, CampaignTemplate, AudienceSegment,
    CampaignSettings, CampaignSuppressionRecord, CampaignEvent
)
from apps.campaigns.forms import (
    CampaignWizardForm, CampaignTemplateForm, AudienceSegmentForm, CampaignSettingsForm
)
from apps.campaigns.permissions import (
    can_view_campaigns, can_create_campaigns, can_edit_campaigns,
    can_schedule_campaigns, can_cancel_campaigns, can_approve_campaigns,
    can_manage_templates, can_manage_audiences, is_business_admin, is_manager_or_admin
)
from apps.campaigns.services.attachment_security import validate_campaign_attachment
from apps.campaigns.services.audience_service import CampaignAudienceService
from apps.campaigns.services.scheduling_service import CampaignSchedulingService
from apps.campaigns.services.analytics_service import CampaignAnalyticsService
from apps.campaigns.services.compliance_service import CampaignComplianceService
from apps.campaigns.services.campaign_ai_service import CampaignAIAssistantService
from apps.crm.models import Customer, Lead, PipelineStage
from apps.integrations.models import ChannelConnection


def _require_business(request):
    business = get_current_business(request)
    if not business:
        raise Http404("Business not found.")
    return business


# ---------------------------------------------------------------------------
# Campaign Dashboard & List
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def campaign_dashboard(request):
    """Main Campaign Dashboard showing KPIs, channel performance, and filtered campaigns."""
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()

    summary = CampaignAnalyticsService.get_dashboard_summary(business)
    channel_breakdown = CampaignAnalyticsService.get_channel_breakdown(business)

    # Filters
    qs = Campaign.objects.filter(business=business).select_related('channel_connection', 'created_by')

    status_filter = request.GET.get('status')
    if status_filter:
        qs = qs.filter(status=status_filter)

    channel_filter = request.GET.get('channel')
    if channel_filter:
        qs = qs.filter(channel_type=channel_filter)

    search_query = request.GET.get('q', '').strip()
    if search_query:
        qs = qs.filter(name__icontains=search_query)

    paginator = Paginator(qs, 15)
    page_number = request.GET.get('page')
    campaigns_page = paginator.get_page(page_number)

    settings, _ = CampaignSettings.objects.get_or_create(business=business)

    return render(request, 'campaigns/dashboard.html', {
        'summary': summary,
        'channel_breakdown': channel_breakdown,
        'campaigns': campaigns_page,
        'status_filter': status_filter or '',
        'channel_filter': channel_filter or '',
        'search_query': search_query,
        'settings': settings,
        'settings_obj': settings,
        'can_create': can_create_campaigns(request, business),
        'is_admin': is_business_admin(request, business),
    })


# ---------------------------------------------------------------------------
# Campaign Creation Wizard & Editor
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def campaign_create(request):
    """Multi-step creation wizard for new broadcast campaigns."""
    business = _require_business(request)
    if not can_create_campaigns(request, business):
        return HttpResponseForbidden()

    settings, _ = CampaignSettings.objects.get_or_create(business=business)

    if request.method == 'POST':
        form = CampaignWizardForm(request.POST, request.FILES, business=business)
        if form.is_valid():
            campaign = form.save(commit=False)
            campaign.business = business
            campaign.created_by = request.user
            campaign.status = Campaign.Status.DRAFT

            # Extract criteria payload from POST
            source_type = request.POST.get('source_type', 'CUSTOMERS')
            categories = request.POST.getlist('customer_categories')
            tags = [t.strip() for t in request.POST.get('customer_tags', '').split(',') if t.strip()]
            stages = request.POST.getlist('lead_stages')

            campaign.audience_criteria = {
                'source_type': source_type,
                'categories': categories,
                'tags': tags,
                'lead_stages': [int(s) for s in stages if s.isdigit()],
            }
            campaign.save()

            # Compile initial audience queue
            eligible, excluded = CampaignAudienceService.compile_campaign_recipients(campaign)

            action = request.POST.get('wizard_action', 'save_draft')
            if action == 'schedule':
                scheduled_time_str = request.POST.get('scheduled_at')
                scheduled_at = None
                if scheduled_time_str:
                    try:
                        scheduled_at = datetime.fromisoformat(scheduled_time_str)
                    except ValueError:
                        scheduled_at = timezone.now()

                try:
                    CampaignSchedulingService.schedule_campaign(
                        campaign=campaign,
                        scheduled_at=scheduled_at,
                        user=request.user,
                        timezone_name=request.POST.get('timezone', 'UTC'),
                    )
                    messages.success(request, f"Campaign '{campaign.name}' scheduled successfully for {campaign.eligible_recipients} recipients.")
                    return redirect('campaign_detail', pk=campaign.pk)
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return redirect('campaign_detail', pk=campaign.pk)

            messages.success(request, f"Campaign '{campaign.name}' saved as draft ({eligible} eligible recipients).")
            return redirect('campaign_detail', pk=campaign.pk)
        else:
            messages.error(request, "Please correct the errors in the campaign form.")
    else:
        form = CampaignWizardForm(business=business)

    connected_channels = ChannelConnection.objects.filter(business=business, status='CONNECTED')
    customer_categories = Customer.Category.choices if hasattr(Customer, 'Category') else []
    pipeline_stages = PipelineStage.objects.filter(business=business).order_by('sort_order')
    saved_segments = AudienceSegment.objects.filter(business=business)
    templates = CampaignTemplate.objects.filter(business=business)

    return render(request, 'campaigns/wizard.html', {
        'form': form,
        'connected_channels': connected_channels,
        'customer_categories': customer_categories,
        'pipeline_stages': pipeline_stages,
        'saved_segments': saved_segments,
        'templates': templates,
        'settings': settings,
        'settings_obj': settings,
    })


@login_required
@business_access_required
def campaign_edit(request, pk: int):
    """Edits an existing draft or pending campaign."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_edit_campaigns(request, business, campaign):
        messages.error(request, "This campaign is active or completed and cannot be modified.")
        return redirect('campaign_detail', pk=pk)

    if request.method == 'POST':
        form = CampaignWizardForm(request.POST, request.FILES, instance=campaign, business=business)
        if form.is_valid():
            campaign = form.save()
            # Recompile audience
            eligible, _ = CampaignAudienceService.compile_campaign_recipients(campaign)
            messages.success(request, f"Campaign updated ({eligible} eligible recipients).")
            return redirect('campaign_detail', pk=campaign.pk)
    else:
        form = CampaignWizardForm(instance=campaign, business=business)

    return render(request, 'campaigns/wizard.html', {
        'form': form,
        'campaign': campaign,
        'is_edit': True,
        'connected_channels': ChannelConnection.objects.filter(business=business, status='CONNECTED'),
        'customer_categories': Customer.Category.choices if hasattr(Customer, 'Category') else [],
        'pipeline_stages': PipelineStage.objects.filter(business=business).order_by('sort_order'),
        'saved_segments': AudienceSegment.objects.filter(business=business),
        'templates': CampaignTemplate.objects.filter(business=business),
        'settings': CampaignSettings.objects.filter(business=business).first(),
    })


# ---------------------------------------------------------------------------
# Campaign Details & Analytics
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def campaign_detail(request, pk: int):
    """Detailed view of campaign configuration, execution funnel, and recipient queue."""
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    recipients_qs = campaign.recipients.all().select_related('customer', 'lead', 'contact')
    status_filter = request.GET.get('recipient_status')
    if status_filter:
        recipients_qs = recipients_qs.filter(status=status_filter)

    paginator = Paginator(recipients_qs, 25)
    page_number = request.GET.get('page')
    recipients_page = paginator.get_page(page_number)

    funnel = CampaignAnalyticsService.get_campaign_funnel(campaign)
    recent_events = campaign.events.all()[:15]

    return render(request, 'campaigns/detail.html', {
        'campaign': campaign,
        'recipients': recipients_page,
        'funnel': funnel,
        'events': recent_events,
        'recipient_status_filter': status_filter or '',
        'can_edit': can_edit_campaigns(request, business, campaign),
        'can_schedule': can_schedule_campaigns(request, business),
        'can_cancel': can_cancel_campaigns(request, business, campaign),
        'can_approve': can_approve_campaigns(request, business),
        'is_admin': is_business_admin(request, business),
    })


@login_required
@business_access_required
def campaign_analytics(request, pk: int):
    """In-depth performance analytics, delivery funnels, and conversion reporting."""
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    funnel = CampaignAnalyticsService.get_campaign_funnel(campaign)

    return render(request, 'campaigns/analytics.html', {
        'campaign': campaign,
        'funnel': funnel,
    })


# ---------------------------------------------------------------------------
# Campaign Actions (Schedule, Pause, Resume, Cancel, Duplicate, Delete)
# ---------------------------------------------------------------------------

@login_required
@business_access_required
@require_POST
def campaign_schedule(request, pk: int):
    """Schedules or immediately launches a campaign broadcast."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_schedule_campaigns(request, business):
        return HttpResponseForbidden()

    scheduled_at_str = request.POST.get('scheduled_at')
    scheduled_at = None
    if scheduled_at_str:
        try:
            scheduled_at = datetime.fromisoformat(scheduled_at_str)
        except ValueError:
            scheduled_at = timezone.now()

    try:
        CampaignSchedulingService.schedule_campaign(
            campaign=campaign,
            scheduled_at=scheduled_at,
            user=request.user,
        )
        messages.success(request, f"Campaign '{campaign.name}' scheduled.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def campaign_pause(request, pk: int):
    """Pauses a currently sending campaign."""
    business = _require_business(request)
    if not can_schedule_campaigns(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=pk, business=business)
    try:
        CampaignSchedulingService.pause_campaign(campaign, request.user)
        messages.success(request, f"Campaign '{campaign.name}' paused.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def campaign_resume(request, pk: int):
    """Resumes a paused campaign."""
    business = _require_business(request)
    if not can_schedule_campaigns(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=pk, business=business)
    try:
        CampaignSchedulingService.resume_campaign(campaign, request.user)
        messages.success(request, f"Campaign '{campaign.name}' resumed.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def campaign_cancel(request, pk: int):
    """Cancels a scheduled or active campaign."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_cancel_campaigns(request, business, campaign):
        return HttpResponseForbidden()

    reason = request.POST.get('reason', '').strip()
    try:
        CampaignSchedulingService.cancel_campaign(campaign, request.user, reason=reason)
        messages.success(request, f"Campaign '{campaign.name}' cancelled.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def campaign_duplicate(request, pk: int):
    """Duplicates an existing campaign into a new DRAFT."""
    business = _require_business(request)
    original = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_create_campaigns(request, business):
        return HttpResponseForbidden()

    with transaction.atomic():
        cloned = Campaign.objects.create(
            business=business,
            name=f"Copy of {original.name}"[:255],
            description=original.description,
            objective=original.objective,
            campaign_type=original.campaign_type,
            status=Campaign.Status.DRAFT,
            channel_connection=original.channel_connection,
            channel_type=original.channel_type,
            audience_segment=original.audience_segment,
            audience_criteria=original.audience_criteria,
            template=original.template,
            message_body=original.message_body,
            media_url=original.media_url,
            cta_title=original.cta_title,
            cta_url=original.cta_url,
            whatsapp_template_name=original.whatsapp_template_name,
            whatsapp_template_params=original.whatsapp_template_params,
            timezone=original.timezone,
            created_by=request.user,
        )
        CampaignAudienceService.compile_campaign_recipients(cloned)

    messages.success(request, f"Campaign duplicated as '{cloned.name}'.")
    return redirect('campaign_detail', pk=cloned.pk)


@login_required
@business_access_required
@require_POST
def campaign_delete(request, pk: int):
    """Deletes a draft or cancelled campaign."""
    business = _require_business(request)
    if not is_manager_or_admin(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if campaign.status not in (Campaign.Status.DRAFT, Campaign.Status.CANCELLED):
        messages.error(request, "Only draft or cancelled campaigns can be deleted.")
        return redirect('campaign_detail', pk=pk)

    name = campaign.name
    campaign.delete()
    messages.success(request, f"Campaign '{name}' deleted.")
    return redirect('campaign_dashboard')


@login_required
@business_access_required
@require_POST
def campaign_approve(request, pk: int):
    """Business Admin approves a pending campaign."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_approve_campaigns(request, business):
        return HttpResponseForbidden()

    try:
        CampaignSchedulingService.approve_campaign(campaign, request.user)
        messages.success(request, f"Campaign '{campaign.name}' approved.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
@require_POST
def campaign_reject(request, pk: int):
    """Business Admin rejects a pending campaign with feedback."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)

    if not can_approve_campaigns(request, business):
        return HttpResponseForbidden()

    reason = request.POST.get('reason', '').strip()
    try:
        CampaignSchedulingService.reject_campaign(campaign, request.user, reason=reason)
        messages.warning(request, f"Campaign '{campaign.name}' rejected and returned to draft.")
    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect('campaign_detail', pk=pk)


# ---------------------------------------------------------------------------
# AJAX & AI Assistant Endpoints
# ---------------------------------------------------------------------------

@login_required
@business_access_required
@require_POST
def api_preview_audience(request):
    """Calculates live recipient eligibility counts for given filter criteria."""
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()
    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        data = request.POST

    channel_type = data.get('channel_type', 'WHATSAPP')
    criteria = {
        'source_type': data.get('source_type', 'CUSTOMERS'),
        'categories': data.get('categories') or data.get('customer_categories', []),
        'tags': [t.strip() for t in data.get('tags', '').split(',') if t.strip()] if isinstance(data.get('tags'), str) else data.get('tags', []),
        'lead_stages': data.get('lead_stages', []),
    }

    result = CampaignAudienceService.preview_audience(business, channel_type, criteria)
    return JsonResponse(result)


@login_required
@business_access_required
@require_POST
def api_ai_generate(request):
    """Generates grounded campaign copy using AI Campaign Assistant."""
    business = _require_business(request)
    if not can_create_campaigns(request, business):
        return HttpResponseForbidden()
    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        data = request.POST

    prompt = data.get('prompt', '').strip()
    tone = data.get('tone', 'PROMOTIONAL')
    channel = data.get('channel_type', 'WHATSAPP')

    if not prompt:
        return JsonResponse({'success': False, 'error': 'Prompt is required.'}, status=400)

    result = CampaignAIAssistantService.generate_campaign_draft(
        business=business,
        prompt=prompt,
        tone=tone,
        channel_type=channel,
        user=request.user,
    )
    return JsonResponse(result)


@login_required
@business_access_required
@require_POST
def api_ai_rewrite(request):
    """Rewrites existing campaign copy with specified tone or optimization."""
    business = _require_business(request)
    if not can_create_campaigns(request, business):
        return HttpResponseForbidden()
    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        data = request.POST

    message_text = data.get('message', '').strip()
    action = data.get('action', 'IMPROVE')
    target_language = data.get('language', '')

    result = CampaignAIAssistantService.rewrite_message(
        business=business,
        original_message=message_text,
        action=action,
        target_language=target_language,
        user=request.user,
    )
    return JsonResponse(result)


# ---------------------------------------------------------------------------
# Templates Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def template_list(request):
    """Lists reusable campaign templates for the business."""
    business = _require_business(request)
    templates = CampaignTemplate.objects.filter(business=business)
    return render(request, 'campaigns/templates/list.html', {
        'templates': templates,
        'can_manage': can_manage_templates(request, business),
    })


@login_required
@business_access_required
def template_create(request):
    """Creates a new campaign template."""
    business = _require_business(request)
    if not can_manage_templates(request, business):
        return HttpResponseForbidden()

    if request.method == 'POST':
        form = CampaignTemplateForm(request.POST)
        if form.is_valid():
            tmpl = form.save(commit=False)
            tmpl.business = business
            tmpl.created_by = request.user
            tmpl.save()
            messages.success(request, f"Template '{tmpl.name}' created.")
            return redirect('campaign_template_list')
    else:
        form = CampaignTemplateForm()

    return render(request, 'campaigns/templates/form.html', {'form': form, 'is_create': True})


@login_required
@business_access_required
def template_edit(request, pk: int):
    """Edits an existing campaign template."""
    business = _require_business(request)
    tmpl = get_object_or_404(CampaignTemplate, pk=pk, business=business)

    if not can_manage_templates(request, business):
        return HttpResponseForbidden()

    if request.method == 'POST':
        form = CampaignTemplateForm(request.POST, instance=tmpl)
        if form.is_valid():
            form.save()
            messages.success(request, f"Template '{tmpl.name}' updated.")
            return redirect('campaign_template_list')
    else:
        form = CampaignTemplateForm(instance=tmpl)

    return render(request, 'campaigns/templates/form.html', {'form': form, 'template': tmpl})


@login_required
@business_access_required
@require_POST
def template_delete(request, pk: int):
    """Deletes a campaign template."""
    business = _require_business(request)
    tmpl = get_object_or_404(CampaignTemplate, pk=pk, business=business)
    if not can_manage_templates(request, business):
        return HttpResponseForbidden()
    tmpl.delete()
    messages.success(request, "Template deleted.")
    return redirect('campaign_template_list')


# ---------------------------------------------------------------------------
# Audience Segments Management
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def segment_list(request):
    """Lists saved audience segments."""
    business = _require_business(request)
    segments = AudienceSegment.objects.filter(business=business)
    return render(request, 'campaigns/segments/list.html', {
        'segments': segments,
        'can_manage': can_manage_audiences(request, business),
    })


@login_required
@business_access_required
def segment_create(request):
    """Creates a new saved audience segment."""
    business = _require_business(request)
    if not can_manage_audiences(request, business):
        return HttpResponseForbidden()

    if request.method == 'POST':
        form = AudienceSegmentForm(request.POST)
        if form.is_valid():
            seg = form.save(commit=False)
            seg.business = business
            seg.created_by = request.user

            categories = request.POST.getlist('categories')
            stages = request.POST.getlist('stages')
            tags = [t.strip() for t in request.POST.get('tags', '').split(',') if t.strip()]

            seg.filter_conditions = {
                'source_type': request.POST.get('source_type', 'CUSTOMERS'),
                'categories': categories,
                'lead_stages': [int(s) for s in stages if s.isdigit()],
                'tags': tags,
            }
            seg.save()
            messages.success(request, f"Segment '{seg.name}' saved.")
            return redirect('campaign_segment_list')
    else:
        form = AudienceSegmentForm()

    return render(request, 'campaigns/segments/form.html', {
        'form': form,
        'is_create': True,
        'customer_categories': Customer.Category.choices if hasattr(Customer, 'Category') else [],
        'pipeline_stages': PipelineStage.objects.filter(business=business).order_by('sort_order'),
    })


@login_required
@business_access_required
@require_POST
def segment_delete(request, pk: int):
    """Deletes an audience segment."""
    business = _require_business(request)
    seg = get_object_or_404(AudienceSegment, pk=pk, business=business)
    if not can_manage_audiences(request, business):
        return HttpResponseForbidden()
    seg.delete()
    messages.success(request, "Audience segment deleted.")
    return redirect('campaign_segment_list')


# ---------------------------------------------------------------------------
# Compliance & Suppression Registry
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def suppression_list(request):
    """Displays marketing suppression records and customer opt-outs."""
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()
    records = CampaignSuppressionRecord.objects.filter(business=business).order_by('-suppressed_at')
    if request.GET.get('show') != 'all':
        records = records.filter(is_active=True)

    paginator = Paginator(records, 25)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'campaigns/suppression/list.html', {
        'records': page_obj,
        'is_admin': is_business_admin(request, business),
    })


@login_required
@business_access_required
@require_POST
def suppression_add(request):
    """Manually adds a destination to the suppression list."""
    business = _require_business(request)
    if not is_business_admin(request, business):
        return HttpResponseForbidden()

    dest = request.POST.get('destination', '').strip()
    channel = request.POST.get('channel_type', 'ALL')
    if dest:
        CampaignComplianceService.suppress_recipient(
            business=business,
            destination=dest,
            channel_type=channel,
            reason=CampaignSuppressionRecord.Reason.MANUAL,
            opt_out_text='Manually added by Business Admin',
            actor=request.user,
        )
        messages.success(request, f"Destination '{dest}' added to suppression list.")
    else:
        messages.error(request, "Valid destination is required.")

    return redirect('campaign_suppression_list')


@login_required
@business_access_required
@require_POST
def suppression_remove(request, pk: int):
    """Auditably deactivates a suppression record instead of silently deleting opt-out history."""
    business = _require_business(request)
    if not is_business_admin(request, business):
        return HttpResponseForbidden()

    record = get_object_or_404(CampaignSuppressionRecord, pk=pk, business=business)
    dest = record.destination
    reason = request.POST.get('reason', '').strip() or 'Admin manual reactivation'
    CampaignComplianceService.revoke_suppression(record, actor=request.user, reason=reason)
    messages.success(request, f"Suppression for '{dest}' deactivated (audit log recorded).")
    return redirect('campaign_suppression_list')


# ---------------------------------------------------------------------------
# Campaign Attachment Upload & Tenant-Isolated Downloads
# ---------------------------------------------------------------------------

@login_required
@business_access_required
@require_POST
def campaign_attachment_upload(request, pk: int):
    """Uploads a validated attachment for a campaign."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=pk, business=business)
    if not can_edit_campaigns(request, business, campaign):
        return HttpResponseForbidden()

    uploaded_file = request.FILES.get('file')
    if not uploaded_file:
        messages.error(request, "No file selected.")
        return redirect('campaign_detail', pk=pk)

    try:
        validate_campaign_attachment(uploaded_file, channel_type=campaign.channel_type)
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, 'messages') else str(exc))
        return redirect('campaign_detail', pk=pk)

    CampaignAttachment.objects.create(
        business=business,
        campaign=campaign,
        file=uploaded_file,
        filename=os.path.basename(uploaded_file.name),
        file_size=uploaded_file.size,
        content_type=getattr(uploaded_file, 'content_type', '') or 'application/octet-stream',
        uploaded_by=request.user,
    )
    messages.success(request, "Attachment uploaded successfully.")
    return redirect('campaign_detail', pk=pk)


@login_required
@business_access_required
def campaign_attachment_download(request, campaign_pk: int, att_pk: int):
    """
    Secure authenticated download for CampaignAttachment.
    Enforces business ownership, role permissions, and X-Content-Type-Options: nosniff.
    """
    business = _require_business(request)
    if not can_view_campaigns(request, business):
        return HttpResponseForbidden()
    campaign = get_object_or_404(Campaign, pk=campaign_pk, business=business)
    att = get_object_or_404(CampaignAttachment, pk=att_pk, campaign=campaign, business=business)

    if not att.file:
        raise Http404("Attachment file not found.")

    try:
        response = FileResponse(
            att.file.open('rb'),
            as_attachment=True,
            filename=os.path.basename(att.filename or att.file.name),
        )
    except Exception:
        raise Http404("Attachment could not be accessed.")

    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@business_access_required
@require_POST
def campaign_attachment_delete(request, campaign_pk: int, att_pk: int):
    """Deletes an attachment on a draft/pending campaign."""
    business = _require_business(request)
    campaign = get_object_or_404(Campaign, pk=campaign_pk, business=business)
    if not can_edit_campaigns(request, business, campaign):
        return HttpResponseForbidden()
    att = get_object_or_404(CampaignAttachment, pk=att_pk, campaign=campaign, business=business)
    if att.file:
        att.file.delete(save=False)
    att.delete()
    messages.success(request, "Attachment deleted.")
    return redirect('campaign_detail', pk=campaign_pk)


# ---------------------------------------------------------------------------
# Campaign Settings
# ---------------------------------------------------------------------------

@login_required
@business_access_required
def campaign_settings_view(request):
    """Manages business-wide campaign quota, approval workflow, and opt-out keywords."""
    business = _require_business(request)
    if not is_business_admin(request, business):
        return HttpResponseForbidden()

    settings, _ = CampaignSettings.objects.get_or_create(business=business)

    if request.method == 'POST':
        form = CampaignSettingsForm(request.POST, instance=settings)
        if form.is_valid():
            s = form.save(commit=False)
            raw_keywords = request.POST.get('opt_out_keywords_text', '')
            s.opt_out_keywords = [k.strip().upper() for k in raw_keywords.split(',') if k.strip()]
            s.save()
            messages.success(request, "Campaign settings updated.")
            return redirect('campaign_settings')
    else:
        form = CampaignSettingsForm(instance=settings)

    keywords_str = ", ".join(settings.opt_out_keywords or [])

    return render(request, 'campaigns/settings.html', {
        'form': form,
        'settings': settings,
        'settings_obj': settings,
        'keywords_str': keywords_str,
    })
