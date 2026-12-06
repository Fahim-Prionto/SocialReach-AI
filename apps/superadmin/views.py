from decimal import Decimal
from django.conf import settings
from django.contrib import messages
from django.db.models import Avg, Count, Q, Sum
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST

from apps.accounts.decorators import super_admin_required
from apps.ai_assistant.models import (
    AIConversationState,
    AIFeedback,
    AIMessageAnalysis,
    AIUsageLog,
    BusinessAISettings,
)
from apps.businesses.models import Business, BusinessMembership
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import WebhookEvent

try:
    from django.contrib.auth import get_user_model
    User = get_user_model()
except Exception:
    User = None


@super_admin_required
def superadmin_dashboard_view(request):
    """Overview dashboard for super admins."""
    total_users = User.objects.count() if User else 0

    businesses_by_status = {
        'total': Business.objects.count(),
        'pending': Business.objects.filter(status=Business.Status.PENDING).count(),
        'approved': Business.objects.filter(status=Business.Status.APPROVED).count(),
        'rejected': Business.objects.filter(status=Business.Status.REJECTED).count(),
        'suspended': Business.objects.filter(status=Business.Status.SUSPENDED).count(),
    }

    recent_businesses = (
        Business.objects.select_related('owner')
        .order_by('-created_at')[:10]
    )

    # Social Media & Messaging Integration Metrics
    integration_stats = {
        'total_fb_pages': ChannelConnection.objects.filter(
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
            status=ChannelConnection.Status.CONNECTED,
        ).count(),
        'total_ig_accounts': ChannelConnection.objects.filter(
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            status=ChannelConnection.Status.CONNECTED,
        ).count(),
        'total_whatsapp': ChannelConnection.objects.filter(
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=ChannelConnection.Status.CONNECTED,
        ).count(),
        'failed_connections': ChannelConnection.objects.filter(
            status=ChannelConnection.Status.ERROR,
        ).count(),
        'reconnection_required': ChannelConnection.objects.filter(
            status__in=[ChannelConnection.Status.ERROR, ChannelConnection.Status.DISCONNECTED],
        ).count(),
        'webhook_failures': WebhookEvent.objects.filter(
            processing_status=WebhookEvent.Status.FAILED,
        ).count(),
    }

    recent_connections = (
        ChannelConnection.objects.select_related('business')
        .order_by('-created_at')[:8]
    )

    from apps.superadmin.services import PlatformOperationsService
    ops_metrics = PlatformOperationsService.get_overview_metrics()

    return render(request, 'superadmin/dashboard.html', {
        'total_users': total_users,
        'businesses_by_status': businesses_by_status,
        'recent_businesses': recent_businesses,
        'integration_stats': integration_stats,
        'recent_connections': recent_connections,
        'ops_metrics': ops_metrics,
    })


@super_admin_required
def superadmin_businesses_view(request):
    """List all businesses with optional status filter."""
    status_filter = request.GET.get('status', '').upper()

    queryset = Business.objects.all().select_related('owner').order_by('-created_at')

    valid_statuses = [s.value for s in Business.Status]
    if status_filter in valid_statuses:
        queryset = queryset.filter(status=status_filter)
    else:
        status_filter = ''

    return render(request, 'superadmin/businesses.html', {
        'businesses': queryset,
        'status_filter': status_filter,
        'status_choices': Business.Status.choices,
    })


@super_admin_required
def superadmin_business_detail_view(request, pk):
    """Detail view for a single business."""
    business = get_object_or_404(Business.objects.select_related('owner'), pk=pk)
    memberships = (
        BusinessMembership.objects.filter(business=business)
        .select_related('user')
        .order_by('created_at')
    )

    return render(request, 'superadmin/business_detail.html', {
        'business': business,
        'memberships': memberships,
    })


@super_admin_required
@require_POST
def superadmin_business_action_view(request, pk):
    """Apply an admin action (approve/reject/suspend/reactivate) to a business."""
    business = get_object_or_404(Business, pk=pk)
    action = request.POST.get('action', '').strip().lower()

    ACTION_MAP = {
        'approve':     (Business.Status.APPROVED,   True),
        'reactivate':  (Business.Status.APPROVED,   True),
        'reject':      (Business.Status.REJECTED,   False),
        'suspend':     (Business.Status.SUSPENDED,  False),
    }

    if action not in ACTION_MAP:
        messages.warning(request, f'Unknown action: "{action}".')
        return redirect('superadmin_business_detail', pk=pk)

    new_status, new_is_active = ACTION_MAP[action]
    business.status = new_status
    business.is_active = new_is_active
    business.save(update_fields=['status', 'is_active', 'updated_at'])

    # Notify the business owner
    try:
        from apps.accounts.email_utils import send_business_status_email
        send_business_status_email(business.owner, business, new_status)
    except Exception:
        # Email failure must never break the admin workflow
        pass

    messages.success(
        request,
        f'Business "{business.name}" has been {action}d successfully.',
    )
    return redirect('superadmin_business_detail', pk=pk)


@super_admin_required
def superadmin_ai_view(request):
    """
    Platform-wide Super Admin AI Intelligence Engine management & analytics view.
    Monitors usage, token volumes, costs, provider configurations, error rates,
    and multi-tenant quota health across all businesses.
    """
    total_requests = AIUsageLog.objects.count()
    total_tokens = AIUsageLog.objects.aggregate(t=Sum('total_tokens'))['t'] or 0
    prompt_tokens = AIUsageLog.objects.aggregate(p=Sum('prompt_tokens'))['p'] or 0
    completion_tokens = AIUsageLog.objects.aggregate(c=Sum('completion_tokens'))['c'] or 0
    total_cost_usd = AIUsageLog.objects.aggregate(cost=Sum('cost_usd'))['cost'] or Decimal('0.000000')

    successful_requests = AIUsageLog.objects.filter(success=True).count()
    failed_requests = AIUsageLog.objects.filter(success=False).count()
    overall_success_rate = round((successful_requests / total_requests * 100), 1) if total_requests > 0 else 100.0

    # Usage breakdown by business
    businesses_usage = (
        Business.objects
        .annotate(
            ai_requests=Count('ai_usage_logs'),
            ai_tokens=Sum('ai_usage_logs__total_tokens'),
            ai_cost=Sum('ai_usage_logs__cost_usd'),
            ai_failures=Count('ai_usage_logs', filter=Q(ai_usage_logs__success=False)),
        )
        .filter(ai_requests__gt=0)
        .order_by('-ai_tokens')
    )

    # Provider & model breakdown
    model_stats = (
        AIUsageLog.objects
        .values('provider', 'model')
        .annotate(
            requests_count=Count('id'),
            tokens_total=Sum('total_tokens'),
            cost_total=Sum('cost_usd'),
            failed_count=Count('id', filter=Q(success=False)),
        )
        .order_by('-requests_count')
    )

    # Failed AI requests log (last 25)
    failed_logs = (
        AIUsageLog.objects
        .filter(success=False)
        .select_related('business', 'conversation')
        .order_by('-created_at')[:25]
    )

    # Handover overview
    handovers_active = AIConversationState.objects.filter(
        mode=AIConversationState.ControlMode.HANDOVER_REQUESTED
    ).count()

    from apps.superadmin.models import PlatformAIProvider
    ai_providers = list(PlatformAIProvider.objects.all())
    active_pool_count = sum(1 for p in ai_providers if p.is_active)

    # Provider configuration info
    has_env_key = bool(getattr(settings, 'OPENAI_API_KEY', ''))
    has_platform_key = has_env_key or active_pool_count > 0
    raw_key = getattr(settings, 'OPENAI_API_KEY', '') or ''
    masked_platform_key = (
        f"Pool ({active_pool_count} active)"
        if active_pool_count > 0
        else (
            f"sk-...{raw_key[-4:]}"
            if has_env_key and len(raw_key) > 8
            else ("CONFIGURED" if has_env_key else "NOT SET")
        )
    )

    provider_config = {
        'default_model': getattr(settings, 'AI_DEFAULT_MODEL', 'gpt-4o-mini'),
        'timeout': getattr(settings, 'AI_REQUEST_TIMEOUT', 30),
        'max_retries': getattr(settings, 'AI_MAX_RETRIES', 3),
        'platform_key_status': masked_platform_key,
        'has_platform_key': has_platform_key,
    }

    context = {
        'total_requests': total_requests,
        'total_tokens': total_tokens,
        'prompt_tokens': prompt_tokens,
        'completion_tokens': completion_tokens,
        'total_cost_usd': total_cost_usd,
        'successful_requests': successful_requests,
        'failed_requests': failed_requests,
        'overall_success_rate': overall_success_rate,
        'businesses_usage': businesses_usage,
        'model_stats': model_stats,
        'failed_logs': failed_logs,
        'handovers_active': handovers_active,
        'provider_config': provider_config,
        'ai_providers': ai_providers,
        'provider_choices': PlatformAIProvider.ProviderType.choices,
        'page_title': 'Super Admin — AI Intelligence Engine',
    }
    return render(request, 'superadmin/ai_analytics.html', context)


@super_admin_required
def superadmin_kb_view(request):
    """Super Admin Knowledge Base & RAG Engine Governance Dashboard."""
    from django.db.models import Sum
    from apps.knowledge_base.models import (
        KnowledgeChunk,
        KnowledgeDocument,
        KnowledgeIndexingJob,
        KnowledgeItem,
        KnowledgeSearchLog,
        KnowledgeSource,
    )
    from apps.knowledge_base.services.vector_store import VectorStore

    vector_engine_status = VectorStore.get_vector_engine_status()

    total_sources = KnowledgeSource.objects.count()
    total_chunks = KnowledgeChunk.objects.count()
    total_documents = KnowledgeDocument.objects.count()
    total_items = KnowledgeItem.objects.count()
    total_jobs = KnowledgeIndexingJob.objects.count()
    total_searches = KnowledgeSearchLog.objects.count()
    businesses_with_kb = Business.objects.filter(knowledge_sources__isnull=False).distinct().count()

    job_completed = KnowledgeIndexingJob.objects.filter(status=KnowledgeIndexingJob.Status.COMPLETED).count()
    job_failed = KnowledgeIndexingJob.objects.filter(status=KnowledgeIndexingJob.Status.FAILED).count()
    job_processing = KnowledgeIndexingJob.objects.filter(
        status__in=[KnowledgeIndexingJob.Status.PROCESSING, KnowledgeIndexingJob.Status.QUEUED]
    ).count()

    job_success_rate = round((job_completed / total_jobs * 100), 1) if total_jobs > 0 else 100.0

    # Aggregate storage and cost metrics
    storage_bytes = KnowledgeDocument.objects.aggregate(total=Sum('file_size_bytes'))['total'] or 0
    storage_mb = round(storage_bytes / (1024 * 1024), 2)
    job_aggregates = KnowledgeIndexingJob.objects.aggregate(
        total_tokens=Sum('tokens_used'),
        total_cost=Sum('cost_usd')
    )
    total_tokens_used = job_aggregates['total_tokens'] or 0
    total_cost_usd = round(float(job_aggregates['total_cost'] or 0.0), 4)

    recent_jobs = KnowledgeIndexingJob.objects.select_related('source', 'business').order_by('-created_at')[:15]
    recent_searches = KnowledgeSearchLog.objects.select_related('business').order_by('-created_at')[:15]

    top_businesses = (
        Business.objects.annotate(source_count=Count('knowledge_sources'))
        .filter(source_count__gt=0)
        .order_by('-source_count')[:10]
    )

    context = {
        'vector_engine_status': vector_engine_status,
        'total_sources': total_sources,
        'total_chunks': total_chunks,
        'total_documents': total_documents,
        'total_items': total_items,
        'total_jobs': total_jobs,
        'total_searches': total_searches,
        'businesses_with_kb': businesses_with_kb,
        'job_completed': job_completed,
        'job_failed': job_failed,
        'job_processing': job_processing,
        'job_success_rate': job_success_rate,
        'storage_mb': storage_mb,
        'total_tokens_used': total_tokens_used,
        'total_cost_usd': total_cost_usd,
        'recent_jobs': recent_jobs,
        'recent_searches': recent_searches,
        'top_businesses': top_businesses,
        'page_title': 'Super Admin — Knowledge Base & RAG Engine',
    }
    return render(request, 'superadmin/kb_analytics.html', context)


@super_admin_required
def superadmin_automation_view(request):
    """Super Admin Cross-Tenant Automation Governance & Metrics."""
    from apps.automation.models import Workflow, WorkflowExecution, WorkflowSchedule, AutomationSettings
    from django.db.models import Count

    total_workflows = Workflow.objects.filter(is_template=False).count()
    active_workflows = Workflow.objects.filter(is_template=False, status=Workflow.Status.ACTIVE).count()
    paused_workflows = Workflow.objects.filter(is_template=False, status=Workflow.Status.PAUSED).count()
    draft_workflows = Workflow.objects.filter(is_template=False, status=Workflow.Status.DRAFT).count()
    template_workflows = Workflow.objects.filter(is_template=True).count()

    total_executions = WorkflowExecution.objects.count()
    completed_executions = WorkflowExecution.objects.filter(status=WorkflowExecution.Status.COMPLETED).count()
    failed_executions = WorkflowExecution.objects.filter(status=WorkflowExecution.Status.FAILED).count()
    running_executions = WorkflowExecution.objects.filter(status=WorkflowExecution.Status.RUNNING).count()
    waiting_executions = WorkflowExecution.objects.filter(status=WorkflowExecution.Status.WAITING).count()

    success_rate = round((completed_executions / total_executions * 100), 1) if total_executions > 0 else 100.0

    recent_executions = WorkflowExecution.objects.select_related('workflow', 'business').order_by('-started_at')[:20]
    recent_failures = WorkflowExecution.objects.filter(status=WorkflowExecution.Status.FAILED).select_related('workflow', 'business').order_by('-started_at')[:10]

    top_businesses = (
        Business.objects.annotate(workflow_count=Count('workflows'))
        .filter(workflow_count__gt=0)
        .order_by('-workflow_count')[:10]
    )

    context = {
        'total_workflows': total_workflows,
        'active_workflows': active_workflows,
        'paused_workflows': paused_workflows,
        'draft_workflows': draft_workflows,
        'template_workflows': template_workflows,
        'total_executions': total_executions,
        'completed_executions': completed_executions,
        'failed_executions': failed_executions,
        'running_executions': running_executions,
        'waiting_executions': waiting_executions,
        'success_rate': success_rate,
        'recent_executions': recent_executions,
        'recent_failures': recent_failures,
        'top_businesses': top_businesses,
        'page_title': 'Super Admin — Intelligent Automation Governance',
    }
    return render(request, 'superadmin/automation_analytics.html', context)


@super_admin_required
def superadmin_campaigns_view(request):
    """Super admin: cross-tenant campaign statistics and health monitoring."""
    from apps.campaigns.models import Campaign, CampaignRecipient
    from django.db.models import Count, Sum, Q
    from django.utils import timezone
    import datetime

    now = timezone.now()
    thirty_days_ago = now - datetime.timedelta(days=30)

    # Cross-tenant stats
    total_campaigns = Campaign.objects.count()
    active_campaigns = Campaign.objects.filter(
        status__in=['SCHEDULED', 'SENDING', 'PAUSED']
    ).count()
    completed_campaigns = Campaign.objects.filter(status='COMPLETED').count()

    # Monthly volumes by business
    business_stats = (
        Campaign.objects.filter(created_at__gte=thirty_days_ago)
        .values('business__name', 'business__id')
        .annotate(
            campaign_count=Count('id'),
            total_sent=Sum('sent_count'),
            total_failed=Sum('failed_count'),
            total_delivered=Sum('delivered_count'),
        )
        .order_by('-campaign_count')[:20]
    )

    # Channel breakdown
    channel_stats = (
        Campaign.objects.values('channel_type')
        .annotate(count=Count('id'), total_sent=Sum('sent_count'))
        .order_by('-count')
    )

    # Status breakdown
    status_stats = (
        Campaign.objects.values('status')
        .annotate(count=Count('id'))
        .order_by('-count')
    )

    # Recent campaigns (last 10)
    recent_campaigns = (
        Campaign.objects.select_related('business').order_by('-created_at')[:10]
    )

    # Queue health: pending / failed recipients
    pending_recipients = CampaignRecipient.objects.filter(status='PENDING').count()
    failed_recipients = CampaignRecipient.objects.filter(status='FAILED').count()

    # Businesses with campaigns this month
    active_businesses = (
        Campaign.objects.filter(created_at__gte=thirty_days_ago)
        .values('business')
        .distinct()
        .count()
    )

    context = {
        'total_campaigns': total_campaigns,
        'active_campaigns': active_campaigns,
        'completed_campaigns': completed_campaigns,
        'business_stats': business_stats,
        'channel_stats': channel_stats,
        'status_stats': status_stats,
        'recent_campaigns': recent_campaigns,
        'pending_recipients': pending_recipients,
        'failed_recipients': failed_recipients,
        'active_businesses': active_businesses,
        'page_title': 'Campaign Management — Super Admin',
    }
    return render(request, 'superadmin/campaigns.html', context)


@super_admin_required
def superadmin_content_studio_view(request):
    """Super admin: cross-tenant Content Studio publishing health, queue, and suspension controls."""
    from django.db.models import Count, Q
    from django.utils import timezone
    from apps.businesses.models import Business
    from apps.content_studio.models import (
        ContentStudioSettings,
        SocialPost,
        SocialPostEvent,
        SocialPostTarget,
    )

    total_posts = SocialPost.objects.count()
    scheduled_count = SocialPost.objects.filter(status=SocialPost.Status.SCHEDULED).count()
    published_count = SocialPost.objects.filter(
        status__in=[SocialPost.Status.PUBLISHED, SocialPost.Status.PARTIALLY_PUBLISHED]
    ).count()
    failed_targets = SocialPostTarget.objects.filter(status=SocialPostTarget.TargetStatus.FAILED).count()
    unknown_targets = SocialPostTarget.objects.filter(
        status=SocialPostTarget.TargetStatus.PUBLISHING,
        dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN,
    ).count()
    stalled_targets = SocialPostTarget.objects.filter(
        status=SocialPostTarget.TargetStatus.PUBLISHING,
        lease_expires_at__lt=timezone.now(),
    ).exclude(dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN).count()

    platform_stats = (
        SocialPostTarget.objects.values('platform')
        .annotate(
            total=Count('id'),
            published=Count('id', filter=Q(status=SocialPostTarget.TargetStatus.PUBLISHED)),
            failed=Count('id', filter=Q(status=SocialPostTarget.TargetStatus.FAILED)),
            scheduled=Count('id', filter=Q(status=SocialPostTarget.TargetStatus.SCHEDULED)),
        )
        .order_by('-total')
    )

    businesses = (
        Business.objects.annotate(
            total_social_posts=Count('social_posts', distinct=True),
            published_social_posts=Count(
                'social_posts',
                filter=Q(social_posts__status__in=[SocialPost.Status.PUBLISHED, SocialPost.Status.PARTIALLY_PUBLISHED]),
                distinct=True,
            ),
            failed_social_targets=Count(
                'social_post_targets',
                filter=Q(social_post_targets__status=SocialPostTarget.TargetStatus.FAILED),
                distinct=True,
            ),
        )
        .select_related('content_studio_settings')
        .order_by('-total_social_posts', 'name')[:30]
    )

    recent_events = (
        SocialPostEvent.objects.filter(
            event_type__in=[
                SocialPostEvent.EventType.FAILED,
                SocialPostEvent.EventType.UNKNOWN_OUTCOME,
                SocialPostEvent.EventType.RECOVERY,
                SocialPostEvent.EventType.SUPERADMIN_SUSPENDED,
                SocialPostEvent.EventType.SUPERADMIN_RESTORED,
            ]
        )
        .select_related('business', 'post', 'actor')
        .order_by('-timestamp')[:15]
    )

    return render(
        request,
        'superadmin/content_studio.html',
        {
            'page_title': 'Content Studio Oversight — Super Admin',
            'total_posts': total_posts,
            'scheduled_count': scheduled_count,
            'published_count': published_count,
            'failed_targets': failed_targets,
            'unknown_targets': unknown_targets,
            'stalled_targets': stalled_targets,
            'platform_stats': platform_stats,
            'businesses': businesses,
            'recent_events': recent_events,
        },
    )


@super_admin_required
def superadmin_content_studio_suspend_toggle(request, business_id: int):
    """Toggle emergency social publishing suspension for a specific tenant business."""
    from django.utils import timezone
    from apps.businesses.models import Business
    from apps.content_studio.models import ContentStudioSettings, SocialPostEvent

    if request.method != 'POST':
        return redirect('superadmin_content_studio')

    biz = get_object_or_404(Business, pk=business_id)
    studio_settings = ContentStudioSettings.for_business(biz)
    reason = (request.POST.get('reason') or '').strip()

    if studio_settings.is_publishing_suspended:
        studio_settings.is_publishing_suspended = False
        studio_settings.suspension_reason = ''
        studio_settings.suspended_by = None
        studio_settings.suspended_at = None
        studio_settings.save()
        SocialPostEvent.objects.create(
            business=biz,
            actor=request.user,
            event_type=SocialPostEvent.EventType.SUPERADMIN_RESTORED,
            details={'reason': reason or 'Restored by Super Admin'},
        )
        messages.success(request, f"Restored Content Studio publishing for {biz.name}.")
    else:
        studio_settings.is_publishing_suspended = True
        studio_settings.suspension_reason = reason or 'Suspended by Super Admin due to policy/API review.'
        studio_settings.suspended_by = request.user
        studio_settings.suspended_at = timezone.now()
        studio_settings.save()
        SocialPostEvent.objects.create(
            business=biz,
            actor=request.user,
            event_type=SocialPostEvent.EventType.SUPERADMIN_SUSPENDED,
            details={'reason': studio_settings.suspension_reason},
        )
        messages.warning(request, f"Suspended Content Studio publishing for {biz.name}.")

    return redirect('superadmin_content_studio')


@super_admin_required
def superadmin_users_view(request):
    q = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', '').strip()
    users_qs = User.objects.all().order_by('-date_joined')
    if q:
        users_qs = users_qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    if role_filter:
        users_qs = users_qs.filter(role=role_filter)
    return render(request, 'superadmin/users.html', {
        'users_list': users_qs[:100],
        'search_q': q,
        'role_filter': role_filter,
    })


@super_admin_required
@require_POST
def superadmin_user_action_view(request, user_id: int):
    from django.core.exceptions import ValidationError
    from apps.superadmin.services import PlatformOperationsService

    target = get_object_or_404(User, pk=user_id)
    action = request.POST.get('action', '').upper()
    reason = request.POST.get('reason', '').strip()
    ip = request.META.get('REMOTE_ADDR')
    try:
        if action == 'DEACTIVATE':
            PlatformOperationsService.deactivate_user(admin_user=request.user, target_user=target, reason=reason, ip_address=ip)
            messages.warning(request, f"Deactivated user {target.email}.")
        elif action == 'REACTIVATE':
            PlatformOperationsService.reactivate_user(admin_user=request.user, target_user=target, reason=reason, ip_address=ip)
            messages.success(request, f"Reactivated user {target.email}.")
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
    return redirect('superadmin_users')


@super_admin_required
def superadmin_integrations_view(request):
    conns = ChannelConnection.objects.select_related('business').order_by('-updated_at')[:100]
    by_status = list(ChannelConnection.objects.values('channel_type', 'status').annotate(total=Count('id')))
    failed_webhooks = WebhookEvent.objects.filter(processing_status=WebhookEvent.Status.FAILED).order_by('-received_at')[:25]
    return render(request, 'superadmin/integrations.html', {
        'connections': conns,
        'by_status': by_status,
        'failed_webhooks': failed_webhooks,
    })


@super_admin_required
def superadmin_system_health_view(request):
    from apps.superadmin.services import PlatformOperationsService
    health = PlatformOperationsService.get_system_health()
    return render(request, 'superadmin/system_health.html', {'health': health})


@super_admin_required
def superadmin_audit_logs_view(request):
    from apps.audit_logs.models import PlatformAuditLog
    logs = PlatformAuditLog.objects.select_related('actor', 'business')[:100]
    return render(request, 'superadmin/audit_logs.html', {'logs': logs})


@super_admin_required
def superadmin_settings_view(request):
    from apps.superadmin.models import PlatformSettings
    from apps.superadmin.services import PlatformAuditService
    ps = PlatformSettings.get_solo()
    if request.method == 'POST':
        prev = {'maintenance_mode': ps.maintenance_mode, 'default_ai_model': ps.default_ai_model}
        ps.platform_name = request.POST.get('platform_name', ps.platform_name).strip()[:120]
        ps.support_email = request.POST.get('support_email', ps.support_email).strip()
        ps.allow_public_registration = request.POST.get('allow_public_registration') == '1'
        ps.require_business_approval = request.POST.get('require_business_approval') == '1'
        ps.default_ai_model = request.POST.get('default_ai_model', ps.default_ai_model).strip()[:80]
        ps.maintenance_mode = request.POST.get('maintenance_mode') == '1'
        ps.maintenance_message = request.POST.get('maintenance_message', ps.maintenance_message).strip()
        ps.landing_hero_badge = request.POST.get('landing_hero_badge', ps.landing_hero_badge).strip()[:120]
        ps.landing_hero_title = request.POST.get('landing_hero_title', ps.landing_hero_title).strip()[:255]
        ps.landing_hero_subtitle = request.POST.get('landing_hero_subtitle', ps.landing_hero_subtitle).strip()
        ps.landing_cta_text = request.POST.get('landing_cta_text', ps.landing_cta_text).strip()[:80]
        ps.landing_show_pricing = request.POST.get('landing_show_pricing') == '1'
        ps.landing_announcement_banner = request.POST.get('landing_announcement_banner', '').strip()[:255]
        ps.updated_by = request.user
        ps.save()
        PlatformAuditService.log(
            actor=request.user,
            action='PLATFORM_SETTINGS_UPDATED',
            target_type='PlatformSettings',
            target_id=ps.pk,
            previous_value=prev,
            new_value={'maintenance_mode': ps.maintenance_mode, 'default_ai_model': ps.default_ai_model},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, "Platform settings updated.")
        return redirect('superadmin_settings')
    return render(request, 'superadmin/settings.html', {'ps': ps})


@super_admin_required
@require_POST
def superadmin_support_start_view(request, business_id: int):
    from django.core.exceptions import ValidationError
    from apps.superadmin.services import PlatformOperationsService
    biz = get_object_or_404(Business, pk=business_id)
    reason = request.POST.get('reason', '').strip()
    try:
        sess = PlatformOperationsService.start_support_session(
            admin_user=request.user, business=biz, reason=reason, ip_address=request.META.get('REMOTE_ADDR')
        )
        request.session['support_access_session_id'] = sess.id
        request.session['active_business_id'] = biz.id
        messages.info(request, f"Read-only support access started for {biz.name}.")
        return redirect('business_dashboard')
    except ValidationError as exc:
        messages.error(request, str(exc))
        return redirect('superadmin_business_detail', pk=biz.id)


@super_admin_required
@require_POST
def superadmin_support_end_view(request, session_id: int):
    from apps.superadmin.models import SupportAccessSession
    from apps.superadmin.services import PlatformOperationsService
    sess = get_object_or_404(SupportAccessSession, pk=session_id, admin_user=request.user)
    PlatformOperationsService.end_support_session(session=sess, admin_user=request.user, ip_address=request.META.get('REMOTE_ADDR'))
    request.session.pop('support_access_session_id', None)
    messages.success(request, "Support access session terminated.")
    return redirect('superadmin_businesses')


@super_admin_required
def superadmin_reports_export_view(request):
    from django.http import HttpResponse
    from apps.superadmin.services import PlatformOperationsService
    report_type = request.GET.get('type', 'businesses')
    csv_data = PlatformOperationsService.export_report_csv(report_type)
    resp = HttpResponse(csv_data, content_type='text/csv; charset=utf-8')
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Content-Disposition'] = f'attachment; filename="platform_{report_type}.csv"'
    return resp


@super_admin_required
@require_POST
def superadmin_ai_provider_create_view(request):
    from apps.superadmin.models import PlatformAIProvider
    from apps.superadmin.services import PlatformAuditService

    name = request.POST.get('name', '').strip()
    raw_key = request.POST.get('api_key', '').strip()
    model_name = request.POST.get('model_name', 'gpt-4o-mini').strip() or 'gpt-4o-mini'
    if not name or not raw_key:
        messages.error(request, "Provider label and API key are required.")
        return redirect('superadmin_ai_analytics')

    limit_raw = request.POST.get('token_limit', '').strip()
    token_limit = int(limit_raw) if limit_raw.isdigit() and int(limit_raw) > 0 else None
    priority_raw = request.POST.get('priority', '1').strip()
    priority = int(priority_raw) if priority_raw.isdigit() and int(priority_raw) > 0 else 1

    entry = PlatformAIProvider(
        name=name[:120],
        provider=request.POST.get('provider', PlatformAIProvider.ProviderType.OPENAI),
        model_name=model_name[:120],
        base_url=request.POST.get('base_url', '').strip(),
        priority=priority,
        token_limit=token_limit,
        created_by=request.user,
    )
    entry.set_api_key(raw_key)
    entry.save()

    PlatformAuditService.log(
        actor=request.user,
        action='PLATFORM_AI_PROVIDER_CREATED',
        target_type='PlatformAIProvider',
        target_id=entry.id,
        new_value={'name': entry.name, 'provider': entry.provider, 'model': entry.model_name, 'priority': entry.priority},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"Added AI provider '{entry.name}' ({entry.model_name}).")
    return redirect('superadmin_ai_analytics')


@super_admin_required
@require_POST
def superadmin_ai_provider_action_view(request, provider_id: int):
    from apps.ai_assistant.providers.platform_router import PlatformAIHealthService
    from apps.superadmin.models import PlatformAIProvider
    from apps.superadmin.services import PlatformAuditService

    entry = get_object_or_404(PlatformAIProvider, pk=provider_id)
    action = request.POST.get('action', '').upper()

    if action == 'CHECK_HEALTH':
        ok, msg = PlatformAIHealthService.check_provider_health(entry)
        if ok:
            messages.success(request, f"{entry.name}: {msg}")
        else:
            messages.warning(request, f"{entry.name} health check failed: {msg}")
    elif action == 'TOGGLE_ACTIVE':
        entry.is_active = not entry.is_active
        entry.save(update_fields=['is_active', 'updated_at'])
        messages.info(request, f"{entry.name} is now {'active' if entry.is_active else 'paused'}.")
    elif action == 'RESET_USAGE':
        entry.tokens_used = 0
        entry.consecutive_failures = 0
        entry.last_error = ''
        entry.health_status = PlatformAIProvider.HealthStatus.UNCHECKED
        entry.save(update_fields=['tokens_used', 'consecutive_failures', 'last_error', 'health_status', 'updated_at'])
        messages.success(request, f"Reset token counter and health status for {entry.name}.")
    elif action == 'DELETE':
        PlatformAuditService.log(
            actor=request.user,
            action='PLATFORM_AI_PROVIDER_DELETED',
            target_type='PlatformAIProvider',
            target_id=entry.id,
            previous_value={'name': entry.name, 'model': entry.model_name},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        entry.delete()
        messages.success(request, "Removed AI provider from pool.")
    return redirect('superadmin_ai_analytics')

    biz = get_object_or_404(Business, pk=business_id)
    studio_settings = ContentStudioSettings.for_business(biz)
    reason = (request.POST.get('reason') or '').strip()

    if studio_settings.is_publishing_suspended:
        studio_settings.is_publishing_suspended = False
        studio_settings.suspension_reason = ''
        studio_settings.suspended_by = None
        studio_settings.suspended_at = None
        studio_settings.save()
        SocialPostEvent.objects.create(
            business=biz,
            actor=request.user,
            event_type=SocialPostEvent.EventType.SUPERADMIN_RESTORED,
            details={'reason': reason or 'Restored by Super Admin'},
        )
        messages.success(request, f"Restored Content Studio publishing for {biz.name}.")
    else:
        studio_settings.is_publishing_suspended = True
        studio_settings.suspension_reason = reason or 'Suspended by Super Admin due to policy/API review.'
        studio_settings.suspended_by = request.user
        studio_settings.suspended_at = timezone.now()
        studio_settings.save()
        SocialPostEvent.objects.create(
            business=biz,
            actor=request.user,
            event_type=SocialPostEvent.EventType.SUPERADMIN_SUSPENDED,
            details={'reason': studio_settings.suspension_reason},
        )
        messages.warning(request, f"Suspended Content Studio publishing for {biz.name}.")

    return redirect('superadmin_content_studio')


@super_admin_required
def superadmin_users_view(request):
    q = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', '').strip()
    users_qs = User.objects.all().order_by('-date_joined')
    if q:
        users_qs = users_qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    if role_filter:
        users_qs = users_qs.filter(role=role_filter)
    return render(request, 'superadmin/users.html', {
        'users_list': users_qs[:100],
        'search_q': q,
        'role_filter': role_filter,
    })


@super_admin_required
@require_POST
def superadmin_user_action_view(request, user_id: int):
    from django.core.exceptions import ValidationError
    from apps.superadmin.services import PlatformOperationsService

    target = get_object_or_404(User, pk=user_id)
    action = request.POST.get('action', '').upper()
    reason = request.POST.get('reason', '').strip()
    ip = request.META.get('REMOTE_ADDR')
    try:
        if action == 'DEACTIVATE':
            PlatformOperationsService.deactivate_user(admin_user=request.user, target_user=target, reason=reason, ip_address=ip)
            messages.warning(request, f"Deactivated user {target.email}.")
        elif action == 'REACTIVATE':
            PlatformOperationsService.reactivate_user(admin_user=request.user, target_user=target, reason=reason, ip_address=ip)
            messages.success(request, f"Reactivated user {target.email}.")
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
    return redirect('superadmin_users')


@super_admin_required
def superadmin_integrations_view(request):
    conns = ChannelConnection.objects.select_related('business').order_by('-updated_at')[:100]
    by_status = list(ChannelConnection.objects.values('channel_type', 'status').annotate(total=Count('id')))
    failed_webhooks = WebhookEvent.objects.filter(processing_status=WebhookEvent.Status.FAILED).order_by('-received_at')[:25]
    return render(request, 'superadmin/integrations.html', {
        'connections': conns,
        'by_status': by_status,
        'failed_webhooks': failed_webhooks,
    })


@super_admin_required
def superadmin_system_health_view(request):
    from apps.superadmin.services import PlatformOperationsService
    health = PlatformOperationsService.get_system_health()
    return render(request, 'superadmin/system_health.html', {'health': health})


@super_admin_required
def superadmin_audit_logs_view(request):
    from apps.audit_logs.models import PlatformAuditLog
    logs = PlatformAuditLog.objects.select_related('actor', 'business')[:100]
    return render(request, 'superadmin/audit_logs.html', {'logs': logs})


@super_admin_required
def superadmin_settings_view(request):
    from apps.superadmin.models import PlatformSettings
    from apps.superadmin.services import PlatformAuditService
    ps = PlatformSettings.get_solo()
    if request.method == 'POST':
        prev = {'maintenance_mode': ps.maintenance_mode, 'default_ai_model': ps.default_ai_model}
        ps.platform_name = request.POST.get('platform_name', ps.platform_name).strip()[:120]
        ps.support_email = request.POST.get('support_email', ps.support_email).strip()
        ps.allow_public_registration = request.POST.get('allow_public_registration') == '1'
        ps.require_business_approval = request.POST.get('require_business_approval') == '1'
        ps.default_ai_model = request.POST.get('default_ai_model', ps.default_ai_model).strip()[:80]
        ps.maintenance_mode = request.POST.get('maintenance_mode') == '1'
        ps.maintenance_message = request.POST.get('maintenance_message', ps.maintenance_message).strip()
        ps.landing_hero_badge = request.POST.get('landing_hero_badge', ps.landing_hero_badge).strip()[:120]
        ps.landing_hero_title = request.POST.get('landing_hero_title', ps.landing_hero_title).strip()[:255]
        ps.landing_hero_subtitle = request.POST.get('landing_hero_subtitle', ps.landing_hero_subtitle).strip()
        ps.landing_cta_text = request.POST.get('landing_cta_text', ps.landing_cta_text).strip()[:80]
        ps.landing_show_pricing = request.POST.get('landing_show_pricing') == '1'
        ps.landing_announcement_banner = request.POST.get('landing_announcement_banner', '').strip()[:255]
        ps.updated_by = request.user
        ps.save()
        PlatformAuditService.log(
            actor=request.user,
            action='PLATFORM_SETTINGS_UPDATED',
            target_type='PlatformSettings',
            target_id=ps.pk,
            previous_value=prev,
            new_value={'maintenance_mode': ps.maintenance_mode, 'default_ai_model': ps.default_ai_model},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        messages.success(request, "Platform settings updated.")
        return redirect('superadmin_settings')
    return render(request, 'superadmin/settings.html', {'ps': ps})


@super_admin_required
@require_POST
def superadmin_support_start_view(request, business_id: int):
    from django.core.exceptions import ValidationError
    from apps.superadmin.services import PlatformOperationsService
    biz = get_object_or_404(Business, pk=business_id)
    reason = request.POST.get('reason', '').strip()
    try:
        sess = PlatformOperationsService.start_support_session(
            admin_user=request.user, business=biz, reason=reason, ip_address=request.META.get('REMOTE_ADDR')
        )
        request.session['support_access_session_id'] = sess.id
        request.session['active_business_id'] = biz.id
        messages.info(request, f"Read-only support access started for {biz.name}.")
        return redirect('business_dashboard')
    except ValidationError as exc:
        messages.error(request, str(exc))
        return redirect('superadmin_business_detail', pk=biz.id)


@super_admin_required
@require_POST
def superadmin_support_end_view(request, session_id: int):
    from apps.superadmin.models import SupportAccessSession
    from apps.superadmin.services import PlatformOperationsService
    sess = get_object_or_404(SupportAccessSession, pk=session_id, admin_user=request.user)
    PlatformOperationsService.end_support_session(session=sess, admin_user=request.user, ip_address=request.META.get('REMOTE_ADDR'))
    request.session.pop('support_access_session_id', None)
    messages.success(request, "Support access session terminated.")
    return redirect('superadmin_businesses')


@super_admin_required
def superadmin_reports_export_view(request):
    from django.http import HttpResponse
    from apps.superadmin.services import PlatformOperationsService
    report_type = request.GET.get('type', 'businesses')
    csv_data = PlatformOperationsService.export_report_csv(report_type)
    resp = HttpResponse(csv_data, content_type='text/csv; charset=utf-8')
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Content-Disposition'] = f'attachment; filename="platform_{report_type}.csv"'
    return resp


@super_admin_required
@require_POST
def superadmin_ai_provider_create_view(request):
    from apps.superadmin.models import PlatformAIProvider
    from apps.superadmin.services import PlatformAuditService

    name = request.POST.get('name', '').strip()
    raw_key = request.POST.get('api_key', '').strip()
    model_name = request.POST.get('model_name', 'gpt-4o-mini').strip() or 'gpt-4o-mini'
    if not name or not raw_key:
        messages.error(request, "Provider label and API key are required.")
        return redirect('superadmin_ai_analytics')

    limit_raw = request.POST.get('token_limit', '').strip()
    token_limit = int(limit_raw) if limit_raw.isdigit() and int(limit_raw) > 0 else None
    priority_raw = request.POST.get('priority', '1').strip()
    priority = int(priority_raw) if priority_raw.isdigit() and int(priority_raw) > 0 else 1

    entry = PlatformAIProvider(
        name=name[:120],
        provider=request.POST.get('provider', PlatformAIProvider.ProviderType.OPENAI),
        model_name=model_name[:120],
        base_url=request.POST.get('base_url', '').strip(),
        priority=priority,
        token_limit=token_limit,
        created_by=request.user,
    )
    entry.set_api_key(raw_key)
    entry.save()

    PlatformAuditService.log(
        actor=request.user,
        action='PLATFORM_AI_PROVIDER_CREATED',
        target_type='PlatformAIProvider',
        target_id=entry.id,
        new_value={'name': entry.name, 'provider': entry.provider, 'model': entry.model_name, 'priority': entry.priority},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    messages.success(request, f"Added AI provider '{entry.name}' ({entry.model_name}).")
    return redirect('superadmin_ai_analytics')


@super_admin_required
@require_POST
def superadmin_ai_provider_action_view(request, provider_id: int):
    from apps.ai_assistant.providers.platform_router import PlatformAIHealthService
    from apps.superadmin.models import PlatformAIProvider
    from apps.superadmin.services import PlatformAuditService

    entry = get_object_or_404(PlatformAIProvider, pk=provider_id)
    action = request.POST.get('action', '').upper()

    if action == 'CHECK_HEALTH':
        ok, msg = PlatformAIHealthService.check_provider_health(entry)
        if ok:
            messages.success(request, f"{entry.name}: {msg}")
        else:
            messages.warning(request, f"{entry.name} health check failed: {msg}")
    elif action == 'TOGGLE_ACTIVE':
        entry.is_active = not entry.is_active
        entry.save(update_fields=['is_active', 'updated_at'])
        messages.info(request, f"{entry.name} is now {'active' if entry.is_active else 'paused'}.")
    elif action == 'RESET_USAGE':
        entry.tokens_used = 0
        entry.consecutive_failures = 0
        entry.last_error = ''
        entry.health_status = PlatformAIProvider.HealthStatus.UNCHECKED
        entry.save(update_fields=['tokens_used', 'consecutive_failures', 'last_error', 'health_status', 'updated_at'])
        messages.success(request, f"Reset token counter and health status for {entry.name}.")
    elif action == 'DELETE':
        PlatformAuditService.log(
            actor=request.user,
            action='PLATFORM_AI_PROVIDER_DELETED',
            target_type='PlatformAIProvider',
            target_id=entry.id,
            previous_value={'name': entry.name, 'model': entry.model_name},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        entry.delete()
        messages.success(request, "Removed AI provider from pool.")
    return redirect('superadmin_ai_analytics')
