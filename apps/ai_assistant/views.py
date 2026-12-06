from __future__ import annotations

import logging
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum, Count, Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership
from apps.ai_assistant.forms import BusinessAISettingsForm
from apps.ai_assistant.models import (
    AIConversationState,
    AIFeedback,
    AIMessageAnalysis,
    AIUsageLog,
    BusinessAISettings,
)
from apps.ai_assistant.services.ai_engine import AIEngine
from apps.ai_assistant.services.prompt_builder import AIPromptBuilder
from apps.ai_assistant.services.response_validator import AIResponseValidator

logger = logging.getLogger(__name__)


@login_required
@business_access_required
def ai_settings_view(request: HttpRequest) -> HttpResponse:
    """
    Business AI Settings & Comprehensive Analytics Dashboard.
    Configure AI persona, tone, auto-reply, restricted topics, telemetry metrics,
    cost tracking, failure logging, feedback history, and human handover statistics.
    """
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    ai_settings = BusinessAISettings.get_for_business(business)

    if request.method == 'POST':
        # Check permissions: only admins can edit settings
        membership = BusinessMembership.objects.filter(
            user=request.user,
            business=business,
            status=BusinessMembership.Status.ACTIVE,
        ).first()
        is_admin = (
            (membership and membership.role == BusinessMembership.Role.BUSINESS_ADMIN)
            or (business.owner_id == request.user.pk)
            or getattr(request.user, 'is_staff', False)
        )
        if not is_admin:
            messages.error(request, "Permission denied: Only business administrators can modify AI settings.")
            return redirect('business_ai_assistant')

        form = BusinessAISettingsForm(request.POST, instance=ai_settings)
        if form.is_valid():
            form.save()
            messages.success(request, "AI Assistant settings updated successfully.")
            return redirect('business_ai_assistant')
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = BusinessAISettingsForm(instance=ai_settings)

    # Comprehensive Telemetry, Cost and KPI metrics for this business
    usage_qs = AIUsageLog.objects.filter(business=business)
    agg_tokens = usage_qs.aggregate(
        total_tokens=Sum('total_tokens'),
        prompt_tokens=Sum('prompt_tokens'),
        completion_tokens=Sum('completion_tokens'),
        total_cost=Sum('cost_usd'),
    )
    total_tokens = agg_tokens['total_tokens'] or 0
    prompt_tokens = agg_tokens['prompt_tokens'] or 0
    completion_tokens = agg_tokens['completion_tokens'] or 0
    estimated_cost_usd = agg_tokens['total_cost'] or Decimal('0.000000')

    total_requests = usage_qs.count()
    successful_requests = usage_qs.filter(success=True).count()
    failed_requests = usage_qs.filter(success=False).count()
    success_rate = round((successful_requests / total_requests * 100), 1) if total_requests > 0 else 100.0

    total_auto_replies = usage_qs.filter(action_type=AIUsageLog.ActionType.AUTO_REPLY).count()
    total_suggestions = usage_qs.filter(action_type=AIUsageLog.ActionType.SUGGESTION).count()
    total_classifications = usage_qs.filter(action_type=AIUsageLog.ActionType.CLASSIFICATION).count()
    total_summaries = usage_qs.filter(action_type=AIUsageLog.ActionType.SUMMARY).count()

    # Handover statistics
    handover_qs = AIConversationState.objects.filter(business=business)
    total_handovers = handover_qs.filter(handover_at__isnull=False).count()
    active_handovers = handover_qs.filter(mode=AIConversationState.ControlMode.HANDOVER_REQUESTED).count()
    resolved_handovers = handover_qs.filter(handover_resolved_at__isnull=False).count()

    # Feedback statistics
    feedback_qs = AIFeedback.objects.filter(business=business)
    total_feedback = feedback_qs.count()
    positive_feedback = feedback_qs.filter(rating=AIFeedback.Rating.HELPFUL).count()
    negative_feedback = feedback_qs.filter(rating=AIFeedback.Rating.UNHELPFUL).count()
    edited_feedback = feedback_qs.filter(rating=AIFeedback.Rating.EDITED).count()

    recent_logs = usage_qs.order_by('-created_at')[:15]
    failed_logs = usage_qs.filter(success=False).order_by('-created_at')[:10]
    recent_interactions = AIMessageAnalysis.objects.filter(business=business).select_related('message', 'conversation').order_by('-created_at')[:15]
    recent_feedback = feedback_qs.select_related('conversation', 'user').order_by('-created_at')[:10]

    context = {
        'business': business,
        'ai_settings': ai_settings,
        'form': form,
        'total_tokens': total_tokens,
        'prompt_tokens': prompt_tokens,
        'completion_tokens': completion_tokens,
        'estimated_cost_usd': estimated_cost_usd,
        'total_requests': total_requests,
        'successful_requests': successful_requests,
        'failed_requests': failed_requests,
        'success_rate': success_rate,
        'total_auto_replies': total_auto_replies,
        'total_suggestions': total_suggestions,
        'total_classifications': total_classifications,
        'total_summaries': total_summaries,
        'total_handovers': total_handovers,
        'active_handovers': active_handovers,
        'resolved_handovers': resolved_handovers,
        'total_feedback': total_feedback,
        'positive_feedback': positive_feedback,
        'negative_feedback': negative_feedback,
        'edited_feedback': edited_feedback,
        'recent_logs': recent_logs,
        'failed_logs': failed_logs,
        'recent_interactions': recent_interactions,
        'recent_feedback': recent_feedback,
        'page_title': 'AI Intelligence Engine',
    }
    return render(request, 'ai_assistant/settings.html', context)


@login_required
@business_access_required
@require_POST
def ai_test_preview_api(request: HttpRequest) -> JsonResponse:
    """
    Interactive test endpoint: simulates processing a customer message
    and returns intent, sentiment, language, and reply preview.
    """
    business = get_current_business(request)
    if not business:
        return JsonResponse({'error': 'No active business selected.'}, status=400)

    ai_settings = BusinessAISettings.get_for_business(business)
    test_message = request.POST.get('test_message', '').strip()

    if not test_message:
        return JsonResponse({'error': 'Message text is required.'}, status=400)

    provider = AIEngine.get_provider_for_business(ai_settings)

    try:
        # 1. Classification
        analysis = provider.analyze_message(test_message)

        # 2. Reply Generation
        system_prompt = AIPromptBuilder.build_system_prompt(ai_settings, customer_language=analysis.language)
        reply_res = provider.generate_reply(
            system_prompt=system_prompt,
            conversation_history=[],
            user_message=test_message,
        )

        # 3. Validation
        is_valid, validated_text, reason = AIResponseValidator.validate_reply(
            reply_text=reply_res.content,
            confidence_score=reply_res.confidence_score,
            ai_settings=ai_settings,
        )

        return JsonResponse({
            'intent': analysis.intent,
            'intent_confidence': round(analysis.intent_confidence, 2),
            'sentiment': analysis.sentiment,
            'language': analysis.language,
            'reply': validated_text,
            'raw_reply': reply_res.content,
            'confidence_score': round(reply_res.confidence_score, 2),
            'is_valid': is_valid,
            'validation_reason': reason,
            'latency_ms': analysis.latency_ms + reply_res.latency_ms,
            'tokens_used': analysis.total_tokens + reply_res.total_tokens,
        })
    except Exception as exc:
        logger.error("AI test preview error: %s", exc)
        return JsonResponse({'error': f"AI processing error: {str(exc)}"}, status=500)


@login_required
@business_access_required
@require_POST
def ai_feedback_api(request: HttpRequest) -> JsonResponse:
    """
    Submits agent feedback on an AI-generated suggestion or response.
    Enforces tenant scoping, records agent corrections, and stores ratings.
    """
    business = get_current_business(request)
    if not business:
        return JsonResponse({'error': 'No active business selected.'}, status=400)

    try:
        import json
        if request.content_type == 'application/json':
            data = json.loads(request.body.decode('utf-8'))
        else:
            data = request.POST

        conversation_id = data.get('conversation_id')
        rating = data.get('rating', '').upper()
        suggested_reply = data.get('suggested_reply', '')
        edited_reply = data.get('edited_reply', '')
        comments = data.get('comments', '')

        valid_ratings = [r.value for r in AIFeedback.Rating]
        if rating not in valid_ratings:
            return JsonResponse({'error': f"Invalid rating. Choose from: {valid_ratings}"}, status=400)

        if not conversation_id:
            return JsonResponse({'error': 'conversation_id is required.'}, status=400)

        from apps.unified_inbox.models import Conversation
        conversation = Conversation.objects.filter(pk=conversation_id, business=business).first()
        if not conversation:
            return JsonResponse({'error': 'Conversation not found or belongs to another business.'}, status=404)

        feedback = AIFeedback.objects.create(
            business=business,
            conversation=conversation,
            user=request.user,
            rating=rating,
            suggested_reply=suggested_reply,
            edited_reply=edited_reply,
            comments=comments,
        )

        return JsonResponse({
            'status': 'success',
            'feedback_id': feedback.pk,
            'rating': feedback.rating,
        }, status=201)
    except Exception as exc:
        logger.error("Error creating AI feedback: %s", exc)
        return JsonResponse({'error': f"Failed to record feedback: {str(exc)}"}, status=500)
