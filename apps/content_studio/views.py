"""Views for Content Studio & Social Media Scheduler."""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required, get_current_business
from apps.content_studio.forms import (
    COMMON_TIMEZONES,
    ContentStudioSettingsForm,
    HashtagCollectionForm,
    SocialContentCategoryForm,
    SocialContentTemplateForm,
    SocialMediaFolderForm,
)
from apps.content_studio.models import (
    ContentStudioSettings,
    HashtagCollection,
    SocialContentCategory,
    SocialContentTemplate,
    SocialMediaAsset,
    SocialMediaFolder,
    SocialPost,
    SocialPostTarget,
)
from apps.content_studio.permissions import (
    can_approve_content,
    can_cancel_scheduled,
    can_create_content,
    can_delete_draft,
    can_edit_content,
    can_manage_media_library,
    can_manage_social_accounts,
    can_manage_templates,
    can_publish_now,
    can_reject_content,
    can_schedule_content,
    can_submit_for_approval,
    can_upload_media,
    can_view_analytics,
    can_view_content_studio,
    is_business_admin,
)
from apps.content_studio.services import (
    AIContentStudioService,
    ContentAnalyticsService,
    ContentApprovalService,
    ContentCalendarService,
    ContentComposerService,
    ContentSchedulingService,
    MediaLibraryService,
    SocialAccountCapabilityService,
    SocialPublishingService,
)


def _get_biz_or_redirect(request):
    business = get_current_business(request)
    if not business:
        return None
    return business


def _forbidden(msg: str = "You do not have permission to perform this action."):
    return HttpResponseForbidden(f"<h1>403 Forbidden</h1><p>{msg}</p>")


def _parse_hashtags(raw: str) -> list[str]:
    if not raw:
        return []
    tokens = raw.replace(',', ' ').replace('\n', ' ').split()
    cleaned: list[str] = []
    seen = set()
    for t in tokens:
        tag = t.strip().lstrip('#')
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            cleaned.append(tag)
    return cleaned


@login_required
@business_access_required
def dashboard_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    ContentComposerService.seed_default_categories(business)
    summary = ContentAnalyticsService.get_dashboard_summary(business)
    studio_settings = ContentStudioSettings.for_business(business)
    return render(
        request,
        'content_studio/dashboard.html',
        {
            'business': business,
            'summary': summary,
            'studio_settings': studio_settings,
            'can_create': can_create_content(request, business),
            'can_approve': can_approve_content(request, business),
            'can_publish': can_publish_now(request, business),
        },
    )


@login_required
@business_access_required
def calendar_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    ContentComposerService.seed_default_categories(business)
    studio_settings = ContentStudioSettings.for_business(business)

    view_mode = request.GET.get('view', 'month')
    tz_name = request.GET.get('tz') or studio_settings.default_timezone or business.timezone or 'UTC'
    platform = request.GET.get('platform', '')
    status = request.GET.get('status', '')
    cat_raw = request.GET.get('category', '')
    category_id = int(cat_raw) if cat_raw.isdigit() else None

    date_str = request.GET.get('date', '')
    ref_date = None
    if date_str:
        try:
            ref_date = date.fromisoformat(date_str)
        except ValueError:
            ref_date = None

    cal_data = ContentCalendarService.get_calendar_data(
        business=business,
        view_mode=view_mode,
        ref_date=ref_date,
        tz_name=tz_name,
        platform=platform,
        status=status,
        category_id=category_id,
    )
    categories = SocialContentCategory.objects.filter(business=business, is_active=True)

    return render(
        request,
        'content_studio/calendar.html',
        {
            'business': business,
            'cal': cal_data,
            'categories': categories,
            'timezones': COMMON_TIMEZONES,
            'platform_filter': platform,
            'status_filter': status,
            'category_filter': category_id,
            'status_choices': SocialPost.Status.choices,
            'can_create': can_create_content(request, business),
            'can_schedule': can_schedule_content(request, business),
        },
    )


@login_required
@business_access_required
@require_POST
def calendar_reschedule_api(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return JsonResponse({'error': 'No active business selected.'}, status=400)
    if not can_schedule_content(request, business):
        return JsonResponse({'error': 'Permission denied.'}, status=403)

    try:
        body = json.loads(request.body.decode('utf-8'))
    except Exception:
        body = request.POST

    post_id = body.get('post_id')
    new_date_str = (body.get('new_date') or '').strip()
    new_datetime_str = (body.get('new_datetime') or '').strip()
    tz_name = (body.get('timezone') or '').strip() or None

    post = get_object_or_404(SocialPost, pk=post_id, business=business)

    try:
        if new_datetime_str:
            dt = datetime.fromisoformat(new_datetime_str)
        elif new_date_str:
            target_d = date.fromisoformat(new_date_str)
            eff_tz = ContentCalendarService.safe_zoneinfo(tz_name or post.timezone or 'UTC')
            if post.scheduled_at:
                old_local = post.scheduled_at.astimezone(eff_tz)
                dt = datetime.combine(target_d, old_local.time())
            else:
                dt = datetime.combine(target_d, datetime.strptime('10:00', '%H:%M').time())
        else:
            return JsonResponse({'error': 'Missing new_date or new_datetime.'}, status=400)

        updated = ContentSchedulingService.reschedule_post(
            post=post,
            new_scheduled_at=dt,
            tz_name=tz_name or post.timezone or 'UTC',
            user=request.user,
        )
        return JsonResponse({
            'success': True,
            'post_id': updated.id,
            'scheduled_at': updated.scheduled_at.isoformat() if updated.scheduled_at else None,
            'status': updated.status,
        })
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        return JsonResponse({'error': msg}, status=400)


@login_required
@business_access_required
def composer_view(request, pk=None):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')

    post = None
    if pk is not None:
        post = get_object_or_404(SocialPost, pk=pk, business=business)
        if not can_edit_content(request, business, post=post):
            messages.error(request, "You cannot edit this post in its current state or role.")
            return redirect('content_studio_post_detail', pk=post.pk)
    else:
        if not can_create_content(request, business):
            return _forbidden()

    ContentComposerService.seed_default_categories(business)
    studio_settings = ContentStudioSettings.for_business(business)
    accounts = SocialAccountCapabilityService.get_business_accounts(business)
    categories = SocialContentCategory.objects.filter(business=business, is_active=True)
    templates_qs = SocialContentTemplate.objects.filter(business=business, is_archived=False)
    media_assets = SocialMediaAsset.objects.filter(business=business, is_archived=False).order_by('-created_at')[:60]
    hashtag_collections = HashtagCollection.objects.filter(business=business)

    selected_template = None
    if post is None and request.GET.get('template', '').isdigit():
        selected_template = SocialContentTemplate.objects.filter(
            pk=int(request.GET['template']), business=business, is_archived=False
        ).first()

    prefill_date = request.GET.get('date', '')

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        base_caption = request.POST.get('base_caption') or ''
        base_hashtags = _parse_hashtags(request.POST.get('base_hashtags') or '')
        link_url = (request.POST.get('link_url') or '').strip()
        first_comment = (request.POST.get('first_comment') or '').strip()
        internal_description = (request.POST.get('internal_description') or '').strip()
        tz_name = (request.POST.get('timezone') or studio_settings.default_timezone or 'UTC').strip()
        ai_generated = request.POST.get('ai_generated') == '1' or (post.ai_generated if post else False)

        cat_id = request.POST.get('category') or ''
        category = (
            SocialContentCategory.objects.filter(pk=int(cat_id), business=business).first()
            if cat_id.isdigit()
            else None
        )
        tmpl_id = request.POST.get('template') or ''
        template = (
            SocialContentTemplate.objects.filter(pk=int(tmpl_id), business=business).first()
            if tmpl_id.isdigit()
            else None
        )

        selected_conn_ids = [int(x) for x in request.POST.getlist('target_connections') if x.isdigit()]
        targets_data = []
        for cid in selected_conn_ids:
            t_caption = request.POST.get(f'caption_{cid}', '')
            t_tags = _parse_hashtags(request.POST.get(f'hashtags_{cid}', ''))
            t_fmt = request.POST.get(f'format_{cid}', '')
            t_link = (request.POST.get(f'link_{cid}', '') or '').strip()
            t_comment = (request.POST.get(f'first_comment_{cid}', '') or '').strip()
            t_assets = [int(a) for a in request.POST.getlist(f'assets_{cid}') if a.isdigit()]
            if not t_assets:
                t_assets = [int(a) for a in request.POST.getlist('shared_assets') if a.isdigit()]
            targets_data.append({
                'channel_connection_id': cid,
                'caption': t_caption,
                'hashtags': t_tags,
                'media_format': t_fmt,
                'link_url': t_link,
                'first_comment': t_comment,
                'asset_ids': t_assets,
            })

        action = request.POST.get('action', 'save_draft')

        try:
            if not title:
                raise ValidationError("Post title is required.")
            if not targets_data:
                raise ValidationError("Select at least one connected Facebook Page or Instagram Professional account.")

            saved_post = ContentComposerService.create_or_update_post(
                business=business,
                user=request.user,
                title=title,
                base_caption=base_caption,
                base_hashtags=base_hashtags,
                category=category,
                template=template,
                link_url=link_url,
                first_comment=first_comment,
                internal_description=internal_description,
                timezone_name=tz_name,
                ai_generated=ai_generated,
                targets_data=targets_data,
                post=post,
            )

            if action == 'submit_approval':
                if not can_submit_for_approval(request, business):
                    raise PermissionDenied("Not permitted to submit for approval.")
                ContentApprovalService.submit_for_approval(saved_post, request.user)
                messages.success(request, f"Post '{saved_post.title}' submitted for approval.")

            elif action == 'schedule':
                if not can_schedule_content(request, business):
                    raise PermissionDenied("Not permitted to schedule posts.")
                sched_raw = (request.POST.get('scheduled_datetime') or '').strip()
                if not sched_raw:
                    raise ValidationError("Provide a scheduled date and time.")
                sched_dt = datetime.fromisoformat(sched_raw)
                ContentSchedulingService.schedule_post(
                    post=saved_post,
                    scheduled_at=sched_dt,
                    tz_name=tz_name,
                    user=request.user,
                )
                messages.success(request, f"Post '{saved_post.title}' scheduled.")

            elif action == 'publish_now':
                if not can_publish_now(request, business):
                    raise PermissionDenied("Not permitted to publish immediately.")
                results = SocialPublishingService.publish_now(saved_post, actor=request.user, execute_sync=True)
                published_cnt = sum(1 for r in results if r.get('status') == 'PUBLISHED')
                messages.info(
                    request,
                    f"Publishing completed for '{saved_post.title}': {published_cnt}/{len(results)} targets published.",
                )
            else:
                messages.success(request, f"Draft '{saved_post.title}' saved.")

            return redirect('content_studio_post_detail', pk=saved_post.pk)

        except (ValidationError, PermissionDenied) as exc:
            err_msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
            messages.error(request, err_msg)

    existing_targets_map: dict[int, dict[str, Any]] = {}
    if post:
        for t in post.targets.prefetch_related('media_assets').all():
            existing_targets_map[t.channel_connection_id] = {
                'target': t,
                'asset_ids': list(t.media_assets.values_list('id', flat=True)),
                'hashtags_str': ', '.join(f"#{h}" for h in (t.hashtags or [])),
            }

    for acc in accounts:
        acc.existing = existing_targets_map.get(acc.connection.id)

    selected_shared_asset_ids: list[int] = []
    if post:
        first_t = post.targets.prefetch_related('media_assets').first()
        if first_t:
            selected_shared_asset_ids = list(first_t.media_assets.values_list('id', flat=True))

    return render(
        request,
        'content_studio/composer.html',
        {
            'business': business,
            'post': post,
            'selected_template': selected_template,
            'prefill_date': prefill_date,
            'accounts': accounts,
            'categories': categories,
            'templates': templates_qs,
            'media_assets': media_assets,
            'hashtag_collections': hashtag_collections,
            'timezones': COMMON_TIMEZONES,
            'studio_settings': studio_settings,
            'existing_targets_map': existing_targets_map,
            'selected_shared_asset_ids': selected_shared_asset_ids,
            'media_formats': SocialPostTarget.MediaFormat.choices,
            'can_schedule': can_schedule_content(request, business),
            'can_publish': can_publish_now(request, business),
            'can_upload_media': can_upload_media(request, business),
        },
    )


@login_required
@business_access_required
def post_detail_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    post = get_object_or_404(
        SocialPost.objects.select_related('category', 'template', 'created_by', 'updated_by'),
        pk=pk,
        business=business,
    )
    targets = post.targets.select_related('channel_connection').prefetch_related('media_assets', 'attempts', 'insights').all()
    approvals = post.approvals.select_related('actor').all()
    events = post.events.select_related('actor', 'target').all()[:40]
    previews = ContentComposerService.build_preview_payload(post)

    try:
        inbox_url = reverse('inbox_list')
    except Exception:
        inbox_url = '/business/inbox/'

    return render(
        request,
        'content_studio/post_detail.html',
        {
            'business': business,
            'post': post,
            'targets': targets,
            'approvals': approvals,
            'events': events,
            'previews': previews,
            'timezones': COMMON_TIMEZONES,
            'inbox_url': inbox_url,
            'can_edit': can_edit_content(request, business, post=post),
            'can_delete': can_delete_draft(request, business, post=post),
            'can_submit': can_submit_for_approval(request, business),
            'can_approve': can_approve_content(request, business),
            'can_reject': can_reject_content(request, business),
            'can_schedule': can_schedule_content(request, business),
            'can_publish': can_publish_now(request, business),
            'can_cancel': can_cancel_scheduled(request, business, post=post),
        },
    )


@login_required
@business_access_required
@require_POST
def post_submit_approval_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_submit_for_approval(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    try:
        ContentApprovalService.submit_for_approval(post, request.user)
        messages.success(request, "Post submitted for review & approval.")
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, str(exc))
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_approve_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_approve_content(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    comments = request.POST.get('comments', '')
    try:
        ContentApprovalService.approve_post(post, request.user, comments=comments)
        messages.success(request, "Post approved for scheduling and publishing.")
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, str(exc))
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_reject_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_reject_content(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    reason = request.POST.get('reason', '')
    try:
        ContentApprovalService.reject_post(post, request.user, reason=reason)
        messages.warning(request, "Post rejected.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_request_changes_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_reject_content(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    comments = request.POST.get('comments', '')
    try:
        ContentApprovalService.request_changes(post, request.user, comments=comments)
        messages.info(request, "Requested edits from author.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_schedule_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_schedule_content(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    sched_raw = (request.POST.get('scheduled_datetime') or '').strip()
    tz_name = (request.POST.get('timezone') or post.timezone or 'UTC').strip()
    try:
        if not sched_raw:
            raise ValidationError("Select a future date and time.")
        dt = datetime.fromisoformat(sched_raw)
        ContentSchedulingService.schedule_post(post=post, scheduled_at=dt, tz_name=tz_name, user=request.user)
        messages.success(request, "Post scheduled.")
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        messages.error(request, msg)
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_publish_now_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_publish_now(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    try:
        results = SocialPublishingService.publish_now(post, actor=request.user, execute_sync=True)
        ok_cnt = sum(1 for r in results if r.get('status') == 'PUBLISHED')
        if ok_cnt == len(results) and results:
            messages.success(request, "Published successfully to all selected accounts.")
        else:
            messages.warning(request, f"Dispatch finished: {ok_cnt}/{len(results)} targets published. Check target details below.")
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        messages.error(request, msg)
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_cancel_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_cancel_scheduled(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    reason = request.POST.get('reason', '')
    try:
        ContentSchedulingService.cancel_post(post=post, user=request.user, reason=reason)
        messages.info(request, "Post cancelled.")
    except ValidationError as exc:
        messages.error(request, str(exc))
    return redirect('content_studio_post_detail', pk=post.pk)


@login_required
@business_access_required
@require_POST
def post_duplicate_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_create_content(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    copy_post = ContentComposerService.duplicate_post(post, request.user)
    messages.success(request, f"Created draft copy '{copy_post.title}'.")
    return redirect('content_studio_post_edit', pk=copy_post.pk)


@login_required
@business_access_required
@require_POST
def post_delete_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    if not can_delete_draft(request, business, post=post):
        return _forbidden("Only editable drafts/cancelled/rejected posts can be deleted by authorized members.")
    title = post.title
    post.delete()
    messages.success(request, f"Deleted post '{title}'.")
    return redirect('content_studio_drafts')


@login_required
@business_access_required
@require_POST
def post_copy_to_campaign_view(request, pk: int):
    """
    Safely creates a Campaign DRAFT pre-populated from a Content Studio post caption
    without auto-sending or bypassing Campaign audience opt-in/suppression rules.
    """
    business = _get_biz_or_redirect(request)
    if not business or not can_view_content_studio(request, business):
        return _forbidden()
    post = get_object_or_404(SocialPost, pk=pk, business=business)
    if post.requires_approval and post.approval_status != SocialPost.ApprovalStatus.APPROVED and post.status != SocialPost.Status.PUBLISHED:
        messages.error(request, "Only approved or published content can be reused into a Campaign draft.")
        return redirect('content_studio_post_detail', pk=post.pk)

    from apps.campaigns.models import Campaign

    draft_camp = Campaign.objects.create(
        business=business,
        name=f"Campaign: {post.title}"[:250],
        description=f"Copied from Content Studio post #{post.id}. Configure an opted-in audience segment before scheduling.",
        status=Campaign.Status.DRAFT,
        message_body=post.base_caption or post.title,
        cta_url=post.link_url or '',
        created_by=request.user,
    )
    messages.success(request, "Created Campaign draft. Select a consenting audience segment before sending.")
    return redirect('campaign_edit', pk=draft_camp.pk)


@login_required
@business_access_required
@require_POST
def target_retry_view(request, target_pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_publish_now(request, business):
        return _forbidden()
    target = get_object_or_404(SocialPostTarget, pk=target_pk, business=business)
    confirm = request.POST.get('confirm_not_published') == '1'
    try:
        SocialPublishingService.retry_target(target, actor=request.user, confirm_not_published=confirm)
        messages.success(request, "Target queued for immediate retry.")
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        messages.error(request, msg)
    return redirect('content_studio_post_detail', pk=target.post_id)


@login_required
@business_access_required
@require_POST
def target_reconcile_view(request, target_pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_publish_now(request, business):
        return _forbidden()
    target = get_object_or_404(SocialPostTarget, pk=target_pk, business=business)
    resolution = request.POST.get('resolution', '').strip()
    provider_post_id = request.POST.get('provider_post_id', '').strip()
    provider_permalink = request.POST.get('provider_permalink', '').strip()
    notes = request.POST.get('notes', '').strip()
    requeue = request.POST.get('requeue') == '1'
    try:
        res = SocialPublishingService.resolve_unknown_target_manually(
            target=target,
            resolution=resolution,
            provider_post_id=provider_post_id,
            provider_permalink=provider_permalink,
            notes=notes,
            actor=request.user,
            requeue=requeue,
        )
        messages.success(request, f"Target reconciliation completed ({res.get('status')}).")
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        messages.error(request, msg)
    return redirect('content_studio_post_detail', pk=target.post_id)


@login_required
@business_access_required
def drafts_list_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    status_filter = request.GET.get('status', '').strip()
    search = request.GET.get('q', '').strip()
    platform = request.GET.get('platform', '').strip()

    posts_qs = (
        SocialPost.objects.filter(business=business)
        .select_related('category', 'created_by')
        .prefetch_related('targets__channel_connection')
        .order_by('-updated_at')
    )
    if status_filter:
        posts_qs = posts_qs.filter(status=status_filter)
    if platform:
        posts_qs = posts_qs.filter(targets__platform=platform).distinct()
    if search:
        posts_qs = posts_qs.filter(Q(title__icontains=search) | Q(base_caption__icontains=search))

    return render(
        request,
        'content_studio/drafts.html',
        {
            'business': business,
            'posts': posts_qs[:100],
            'status_filter': status_filter,
            'platform_filter': platform,
            'search': search,
            'status_choices': SocialPost.Status.choices,
            'can_create': can_create_content(request, business),
        },
    )


@login_required
@business_access_required
def media_library_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    folder_id = request.GET.get('folder', '')
    media_type = request.GET.get('type', '')
    q = request.GET.get('q', '').strip()

    assets_qs = (
        SocialMediaAsset.objects.filter(business=business, is_archived=False)
        .select_related('folder', 'category', 'uploaded_by')
        .order_by('-created_at')
    )
    if folder_id.isdigit():
        assets_qs = assets_qs.filter(folder_id=int(folder_id))
    if media_type in (SocialMediaAsset.MediaType.IMAGE, SocialMediaAsset.MediaType.VIDEO):
        assets_qs = assets_qs.filter(media_type=media_type)
    if q:
        assets_qs = assets_qs.filter(
            Q(title__icontains=q) | Q(original_filename__icontains=q) | Q(description__icontains=q)
        )

    folders = SocialMediaFolder.objects.filter(business=business)
    categories = SocialContentCategory.objects.filter(business=business, is_active=True)

    return render(
        request,
        'content_studio/media_library.html',
        {
            'business': business,
            'assets': assets_qs[:120],
            'folders': folders,
            'categories': categories,
            'folder_form': SocialMediaFolderForm(),
            'folder_filter': int(folder_id) if folder_id.isdigit() else None,
            'type_filter': media_type,
            'search': q,
            'can_upload': can_upload_media(request, business),
            'can_manage': can_manage_media_library(request, business),
        },
    )


@login_required
@business_access_required
@require_POST
def media_upload_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_upload_media(request, business):
        return _forbidden()

    uploaded = request.FILES.get('file')
    if not uploaded:
        messages.error(request, "Please select an image or video file to upload.")
        return redirect('content_studio_media')

    folder = None
    if request.POST.get('folder', '').isdigit():
        folder = SocialMediaFolder.objects.filter(pk=int(request.POST['folder']), business=business).first()

    category = None
    if request.POST.get('category', '').isdigit():
        category = SocialContentCategory.objects.filter(pk=int(request.POST['category']), business=business).first()

    tags = _parse_hashtags(request.POST.get('tags', ''))
    try:
        asset = MediaLibraryService.upload_asset(
            business=business,
            uploaded_file=uploaded,
            user=request.user,
            title=request.POST.get('title', ''),
            description=request.POST.get('description', ''),
            alt_text=request.POST.get('alt_text', ''),
            tags=tags,
            folder=folder,
            category=category,
        )
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'asset': {
                    'id': asset.id,
                    'title': asset.title or asset.original_filename,
                    'media_type': asset.media_type,
                    'serve_url': reverse('content_studio_media_serve', args=[asset.id]),
                },
            })
        messages.success(request, f"Uploaded '{asset.title or asset.original_filename}'.")
    except ValidationError as exc:
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': msg}, status=400)
        messages.error(request, msg)

    return redirect('content_studio_media')


@login_required
@business_access_required
def media_serve_view(request, pk: int):
    """Tenant-isolated authenticated media asset file streaming with nosniff header."""
    business = _get_biz_or_redirect(request)
    if not business or not can_view_content_studio(request, business):
        return _forbidden()
    asset = get_object_or_404(SocialMediaAsset, pk=pk, business=business, is_archived=False)
    if not asset.stored_file or not os.path.exists(asset.stored_file.path):
        raise Http404("Media file not found.")
    response = FileResponse(open(asset.stored_file.path, 'rb'), content_type=asset.mime_type or 'application/octet-stream')
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Disposition'] = f'inline; filename="{os.path.basename(asset.original_filename)}"'
    return response


def media_signed_deliver_view(request, token: str):
    """
    Short-lived signed HTTPS delivery endpoint for Meta crawlers fetching publishing media.
    Scoped to (asset_id, business_id, target_id) with strict expiration and nosniff headers.
    """
    from django.core import signing
    from apps.content_studio.services.facebook_publishing_service import (
        MEDIA_DELIVERY_MAX_AGE_SECONDS,
        verify_signed_media_token,
    )

    try:
        payload = verify_signed_media_token(token, max_age=MEDIA_DELIVERY_MAX_AGE_SECONDS)
    except (signing.SignatureExpired, signing.BadSignature):
        return HttpResponseForbidden("Invalid or expired media delivery token.")

    asset_id = payload.get('a')
    business_id = payload.get('b')
    target_id = payload.get('t') or 0
    if not asset_id or not business_id:
        return HttpResponseForbidden("Malformed media delivery token.")

    asset = SocialMediaAsset.objects.filter(
        pk=asset_id,
        business_id=business_id,
        is_archived=False,
    ).first()
    if not asset:
        raise Http404("Media asset not found.")

    if target_id:
        target_valid = SocialPostTarget.objects.filter(
            pk=target_id,
            business_id=business_id,
            media_assets=asset,
        ).exclude(status=SocialPostTarget.TargetStatus.CANCELLED).exists()
        if not target_valid:
            return HttpResponseForbidden("Media token does not match an active publishing target.")

    if not asset.stored_file or not os.path.exists(asset.stored_file.path):
        raise Http404("Media file not found.")

    response = FileResponse(open(asset.stored_file.path, 'rb'), content_type=asset.mime_type or 'application/octet-stream')
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    response['Content-Disposition'] = f'inline; filename="{os.path.basename(asset.original_filename)}"'
    return response


@login_required
@business_access_required
@require_POST
def media_delete_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_media_library(request, business):
        return _forbidden()
    asset = get_object_or_404(SocialMediaAsset, pk=pk, business=business)
    try:
        MediaLibraryService.delete_unused_asset(asset)
        messages.success(request, "Media asset removed.")
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc))
    return redirect('content_studio_media')


@login_required
@business_access_required
@require_POST
def folder_create_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_media_library(request, business):
        return _forbidden()
    form = SocialMediaFolderForm(request.POST)
    if form.is_valid():
        folder = form.save(commit=False)
        folder.business = business
        folder.created_by = request.user
        try:
            folder.save()
            messages.success(request, f"Created folder '{folder.name}'.")
        except Exception:
            messages.error(request, "A folder with that name already exists.")
    else:
        messages.error(request, "Invalid folder name.")
    return redirect('content_studio_media')


@login_required
@business_access_required
def template_list_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    templates_qs = SocialContentTemplate.objects.filter(business=business, is_archived=False).select_related('category')
    hashtag_collections = HashtagCollection.objects.filter(business=business).select_related('category')
    return render(
        request,
        'content_studio/templates_list.html',
        {
            'business': business,
            'templates': templates_qs,
            'hashtag_collections': hashtag_collections,
            'hashtag_form': HashtagCollectionForm(business=business),
            'can_manage': can_manage_templates(request, business),
            'can_create': can_create_content(request, business),
        },
    )


@login_required
@business_access_required
def template_create_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_templates(request, business):
        return _forbidden()
    ContentComposerService.seed_default_categories(business)

    if request.method == 'POST':
        form = SocialContentTemplateForm(request.POST, business=business)
        if form.is_valid():
            tmpl = form.save(commit=False)
            tmpl.business = business
            tmpl.created_by = request.user
            tmpl.default_hashtags = _parse_hashtags(form.cleaned_data.get('default_hashtags_csv', ''))
            tmpl.save()
            messages.success(request, f"Created template '{tmpl.name}'.")
            return redirect('content_studio_templates')
    else:
        form = SocialContentTemplateForm(business=business)

    return render(
        request,
        'content_studio/template_form.html',
        {'business': business, 'form': form, 'is_edit': False},
    )


@login_required
@business_access_required
def template_edit_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_templates(request, business):
        return _forbidden()
    tmpl = get_object_or_404(SocialContentTemplate, pk=pk, business=business, is_archived=False)

    if request.method == 'POST':
        form = SocialContentTemplateForm(request.POST, instance=tmpl, business=business)
        if form.is_valid():
            updated = form.save(commit=False)
            updated.default_hashtags = _parse_hashtags(form.cleaned_data.get('default_hashtags_csv', ''))
            updated.save()
            messages.success(request, f"Updated template '{updated.name}'.")
            return redirect('content_studio_templates')
    else:
        form = SocialContentTemplateForm(instance=tmpl, business=business)

    return render(
        request,
        'content_studio/template_form.html',
        {'business': business, 'form': form, 'template': tmpl, 'is_edit': True},
    )


@login_required
@business_access_required
@require_POST
def template_delete_view(request, pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_templates(request, business):
        return _forbidden()
    tmpl = get_object_or_404(SocialContentTemplate, pk=pk, business=business)
    tmpl.is_archived = True
    tmpl.save(update_fields=['is_archived', 'updated_at'])
    messages.success(request, f"Archived template '{tmpl.name}'.")
    return redirect('content_studio_templates')


@login_required
@business_access_required
@require_POST
def hashtag_collection_create_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_templates(request, business):
        return _forbidden()
    form = HashtagCollectionForm(request.POST, business=business)
    if form.is_valid():
        hc = form.save(commit=False)
        hc.business = business
        hc.created_by = request.user
        hc.hashtags = _parse_hashtags(form.cleaned_data.get('hashtags_text', ''))
        hc.save()
        messages.success(request, f"Saved hashtag collection '{hc.name}'.")
    else:
        messages.error(request, "Invalid hashtag collection.")
    return redirect('content_studio_templates')


@login_required
@business_access_required
def accounts_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_content_studio(request, business):
        return _forbidden()

    accounts = SocialAccountCapabilityService.get_business_accounts(business)
    return render(
        request,
        'content_studio/accounts.html',
        {
            'business': business,
            'accounts': accounts,
            'can_manage_accounts': can_manage_social_accounts(request, business),
        },
    )


@login_required
@business_access_required
@require_POST
def account_refresh_view(request, conn_pk: int):
    business = _get_biz_or_redirect(request)
    if not business or not can_manage_social_accounts(request, business):
        return _forbidden()
    from apps.integrations.models import ChannelConnection

    conn = get_object_or_404(ChannelConnection, pk=conn_pk, business=business)
    res = SocialAccountCapabilityService.refresh_account_permissions(conn)
    if res.get('ok'):
        messages.success(request, f"Refreshed permissions for {conn.display_name}.")
    else:
        messages.warning(request, f"Refresh warning for {conn.display_name}: {res.get('error', 'Unknown error')}")
    return redirect('content_studio_accounts')


@login_required
@business_access_required
def analytics_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not can_view_analytics(request, business):
        return _forbidden()

    days_raw = request.GET.get('days', '30')
    days = int(days_raw) if days_raw.isdigit() and int(days_raw) in (7, 30, 90) else 30
    platform = request.GET.get('platform', '').strip()
    report = ContentAnalyticsService.get_analytics_report(business, days=days, platform=platform)
    return render(
        request,
        'content_studio/analytics.html',
        {
            'business': business,
            'report': report,
            'days': days,
            'platform_filter': platform,
        },
    )


@login_required
@business_access_required
@require_POST
def analytics_sync_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_view_analytics(request, business):
        return _forbidden()
    res = ContentAnalyticsService.refresh_business_insights(business, days=30, limit=30)
    messages.info(
        request,
        f"Meta insights sync completed: {res['synced']} updated, {res['unavailable']} unavailable from provider.",
    )
    return redirect('content_studio_analytics')


@login_required
@business_access_required
def settings_view(request):
    business = _get_biz_or_redirect(request)
    if not business:
        return redirect('business_select')
    if not is_business_admin(request, business):
        return _forbidden("Only Business Admins can manage Content Studio governance settings.")

    ContentComposerService.seed_default_categories(business)
    studio_settings = ContentStudioSettings.for_business(business)
    categories = SocialContentCategory.objects.filter(business=business)

    if request.method == 'POST':
        form = ContentStudioSettingsForm(request.POST, instance=studio_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "Content Studio settings updated.")
            return redirect('content_studio_settings')
    else:
        form = ContentStudioSettingsForm(instance=studio_settings)

    return render(
        request,
        'content_studio/settings.html',
        {
            'business': business,
            'studio_settings': studio_settings,
            'form': form,
            'categories': categories,
            'category_form': SocialContentCategoryForm(),
        },
    )


@login_required
@business_access_required
@require_POST
def category_create_view(request):
    business = _get_biz_or_redirect(request)
    if not business or not is_business_admin(request, business):
        return _forbidden()
    form = SocialContentCategoryForm(request.POST)
    if form.is_valid():
        cat = form.save(commit=False)
        cat.business = business
        cat.save()
        messages.success(request, f"Created category '{cat.name}'.")
    else:
        messages.error(request, "Invalid category data.")
    return redirect('content_studio_settings')


# ==============================================================================
# AI AJAX Endpoints
# ==============================================================================

@login_required
@business_access_required
@require_POST
def api_ai_caption(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_create_content(request, business):
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        payload = request.POST

    res = AIContentStudioService.generate_caption(
        business=business,
        prompt=payload.get('prompt', ''),
        platform=payload.get('platform', 'BOTH'),
        tone=payload.get('tone', 'FRIENDLY'),
        language=payload.get('language', 'English'),
        include_kb=payload.get('include_kb', True),
        user=request.user,
    )
    return JsonResponse(res, status=200 if res.get('success') else 400)


@login_required
@business_access_required
@require_POST
def api_ai_rewrite(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_create_content(request, business):
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        payload = request.POST

    res = AIContentStudioService.rewrite_caption(
        business=business,
        original_caption=payload.get('caption', ''),
        action=payload.get('action', 'IMPROVE'),
        target_language=payload.get('target_language', ''),
        platform=payload.get('platform', 'FACEBOOK'),
        user=request.user,
    )
    return JsonResponse(res, status=200 if res.get('success') else 400)


@login_required
@business_access_required
@require_POST
def api_ai_hashtags(request):
    business = _get_biz_or_redirect(request)
    if not business or not can_create_content(request, business):
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        payload = request.POST

    res = AIContentStudioService.generate_hashtags(
        business=business,
        topic=payload.get('topic', ''),
        platform=payload.get('platform', 'INSTAGRAM'),
        count=int(payload.get('count') or 12),
        user=request.user,
    )
    return JsonResponse(res, status=200 if res.get('success') else 400)
