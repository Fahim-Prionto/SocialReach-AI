"""
DRF API views for the Unified Inbox.
All views enforce tenant isolation via request.current_business.
"""
from __future__ import annotations

import logging

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.unified_inbox.api.serializers import (
    ConversationDetailSerializer,
    ConversationListSerializer,
    MessageSerializer,
)
from apps.unified_inbox.models import Conversation, Message
from apps.integrations.models import ChannelConnection
from apps.whatsapp.services.message_service import WhatsAppMessageService
from apps.integrations.services.messenger_service import MessengerService
from apps.integrations.services.instagram_service import InstagramService

logger = logging.getLogger(__name__)


def _get_business(request):
    """Return the current business from the tenant middleware."""
    return getattr(request, 'current_business', None)


class ConversationListView(APIView):
    """GET /business/inbox/api/conversations/"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        business = _get_business(request)
        if not business:
            return Response({'detail': 'No business selected.'}, status=400)

        qs = Conversation.objects.filter(
            business=business,
            is_archived=False,
        ).select_related('contact', 'assigned_to', 'channel_connection').order_by(
            '-last_message_at', '-created_at'
        )

        # Filters
        status_filter = request.query_params.get('status')
        channel_filter = request.query_params.get('channel')
        assigned_filter = request.query_params.get('assigned_to')
        search = request.query_params.get('search', '').strip()

        if status_filter:
            qs = qs.filter(status=status_filter.upper())
        if channel_filter:
            qs = qs.filter(channel_type=channel_filter.upper())
        if assigned_filter == 'me':
            qs = qs.filter(assigned_to=request.user)
        elif assigned_filter == 'unassigned':
            qs = qs.filter(assigned_to__isnull=True)
        if search:
            qs = qs.filter(contact__full_name__icontains=search)

        serializer = ConversationListSerializer(qs[:100], many=True)
        return Response(serializer.data)


class ConversationDetailView(APIView):
    """GET /business/inbox/api/conversations/<id>/"""
    permission_classes = [IsAuthenticated]

    def get(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(
            Conversation,
            pk=conversation_id,
            business=business,
        )
        serializer = ConversationDetailSerializer(conv)
        return Response(serializer.data)


class MessageListView(APIView):
    """GET /business/inbox/api/conversations/<id>/messages/"""
    permission_classes = [IsAuthenticated]

    def get(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)

        # Mark as read (reset unread count)
        Conversation.objects.filter(pk=conv.pk).update(unread_count=0)

        messages_qs = (
            Message.objects
            .filter(conversation=conv)
            .select_related('sender_user', 'sender_contact')
            .order_by('created_at')
        )
        serializer = MessageSerializer(messages_qs, many=True)
        return Response(serializer.data)


class SendMessageView(APIView):
    """POST /business/inbox/api/conversations/<id>/send/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)

        text = request.data.get('text', '').strip()
        is_note = request.data.get('is_internal_note', False)

        if not text:
            return Response({'detail': 'Message text is required.'}, status=400)

        if is_note:
            # Internal note — save only, never sent to customer
            msg = Message.objects.create(
                business=business,
                conversation=conv,
                sender_type=Message.SenderType.TEAM_MEMBER,
                sender_user=request.user,
                direction=Message.Direction.OUTBOUND,
                message_type=Message.MessageType.TEXT,
                text_content=text,
                delivery_status=Message.DeliveryStatus.SENT,
                is_internal_note=True,
            )
            return Response(MessageSerializer(msg).data, status=201)

        try:
            if conv.channel_type == ChannelConnection.ChannelType.WHATSAPP:
                msg = WhatsAppMessageService.send_text_message(
                    conversation=conv,
                    text=text,
                    sender_user=request.user,
                )
            elif conv.channel_type == ChannelConnection.ChannelType.FACEBOOK:
                msg = MessengerService.send_text_message(
                    conversation=conv,
                    text=text,
                    sender_user=request.user,
                )
            elif conv.channel_type == ChannelConnection.ChannelType.INSTAGRAM:
                msg = InstagramService.send_text_message(
                    conversation=conv,
                    text=text,
                    sender_user=request.user,
                )
            else:
                return Response({'detail': f'Sending is not supported for channel {conv.channel_type}.'}, status=400)

            return Response(MessageSerializer(msg).data, status=201)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=400)
        except Exception as exc:
            logger.error("Send message error (conv #%d, channel %s): %s", conversation_id, conv.channel_type, exc)
            return Response({'detail': 'Failed to send message. Please try again.'}, status=500)


class AssignConversationView(APIView):
    """POST /business/inbox/api/conversations/<id>/assign/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        user_id = request.data.get('user_id')
        if user_id:
            from apps.accounts.models import User
            try:
                user = User.objects.get(pk=user_id)
                conv.assigned_to = user
            except User.DoesNotExist:
                return Response({'detail': 'User not found.'}, status=404)
        else:
            conv.assigned_to = None
        conv.save(update_fields=['assigned_to', 'updated_at'])
        return Response({'assigned_to': user_id})


class UpdateStatusView(APIView):
    """POST /business/inbox/api/conversations/<id>/status/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        new_status = request.data.get('status', '').upper()
        valid = [s.value for s in Conversation.Status]
        if new_status not in valid:
            return Response({'detail': f'Invalid status. Choose from: {valid}'}, status=400)
        conv.status = new_status
        conv.save(update_fields=['status', 'updated_at'])
        return Response({'status': conv.status})


class UpdatePriorityView(APIView):
    """POST /business/inbox/api/conversations/<id>/priority/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        new_priority = request.data.get('priority', '').upper()
        valid = [p.value for p in Conversation.Priority]
        if new_priority not in valid:
            return Response({'detail': f'Invalid priority. Choose from: {valid}'}, status=400)
        conv.priority = new_priority
        conv.save(update_fields=['priority', 'updated_at'])
        return Response({'priority': conv.priority})


# ─── AI Intelligence Engine API Views ────────────────────────────────────────

class ConversationAIStateView(APIView):
    """GET /business/inbox/api/conversations/<id>/ai/"""
    permission_classes = [IsAuthenticated]

    def get(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        from apps.ai_assistant.models import AIConversationState, BusinessAISettings
        ai_settings = BusinessAISettings.get_for_business(business)
        ai_state, _ = AIConversationState.objects.get_or_create(
            conversation=conv,
            defaults={'business': business},
        )
        return Response({
            'ai_enabled': ai_settings.is_enabled,
            'mode': ai_state.mode,
            'detected_intent': ai_state.detected_intent,
            'detected_sentiment': ai_state.detected_sentiment,
            'detected_language': ai_state.detected_language,
            'last_suggestion': ai_state.last_suggestion,
            'last_suggestion_confidence': ai_state.last_suggestion_confidence,
            'conversation_summary': ai_state.conversation_summary,
            'summary_updated_at': ai_state.summary_updated_at,
            'handover_reason': ai_state.handover_reason,
            'handover_at': ai_state.handover_at,
            'auto_reply_enabled': ai_settings.auto_reply_enabled,
            'suggestions_enabled': ai_settings.suggestions_enabled,
        })


class ConversationAISuggestView(APIView):
    """POST /business/inbox/api/conversations/<id>/ai/suggest/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        from apps.ai_assistant.models import AIUsageLog
        from apps.ai_assistant.services.ai_engine import AIEngine
        try:
            result = AIEngine.generate_suggestion(conv)
            provider_error = ''
            if result.model == 'fallback':
                last_err = (
                    AIUsageLog.objects.filter(
                        business=business,
                        conversation=conv,
                        success=False,
                    )
                    .exclude(error_message='')
                    .order_by('-created_at')
                    .values_list('error_message', flat=True)
                    .first()
                )
                provider_error = last_err or 'AI provider unavailable.'
            return Response({
                'suggested_reply': result.content,
                'confidence_score': result.confidence_score,
                'model': result.model,
                'latency_ms': result.latency_ms,
                'provider_error': provider_error,
            })
        except Exception as exc:
            logger.error("Error generating AI suggestion for conv #%d: %s", conversation_id, exc)
            return Response({'detail': f'Failed to generate suggestion: {str(exc)}'}, status=500)


class ConversationAISummarizeView(APIView):
    """POST /business/inbox/api/conversations/<id>/ai/summarize/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        from apps.ai_assistant.services.ai_engine import AIEngine
        try:
            result = AIEngine.generate_summary(conv)
            return Response({
                'summary': result.summary,
                'main_question': result.main_question,
                'previous_issues': result.previous_issues,
                'commitments_made': result.commitments_made,
                'current_status': result.current_status,
                'recommended_action': result.recommended_action,
            })
        except Exception as exc:
            logger.error("Error summarizing conversation #%d: %s", conversation_id, exc)
            return Response({'detail': f'Failed to summarize conversation: {str(exc)}'}, status=500)


class ConversationAIHandoverView(APIView):
    """POST /business/inbox/api/conversations/<id>/ai/handover/"""
    permission_classes = [IsAuthenticated]

    def post(self, request, conversation_id):
        business = _get_business(request)
        conv = get_object_or_404(Conversation, pk=conversation_id, business=business)
        action = request.data.get('action', 'claim')  # 'claim', 'return_to_ai', 'request_handover'
        from apps.ai_assistant.services.handover_service import AIHandoverService

        if action == 'claim':
            state = AIHandoverService.claim_control(conv, request.user)
        elif action == 'return_to_ai':
            state = AIHandoverService.return_to_ai(conv)
        elif action == 'request_handover':
            reason = request.data.get('reason', 'AGENT_REQUESTED')
            state = AIHandoverService.execute_handover(conv, reason)
        else:
            return Response({
                'detail': f"Invalid action: {action}. Choose from ['claim', 'return_to_ai', 'request_handover']"
            }, status=400)

        return Response({
            'mode': state.mode,
            'handover_reason': state.handover_reason,
            'handover_at': state.handover_at,
        })


class SyncInboxView(APIView):
    """POST /business/inbox/api/sync/ — Flush pending Meta webhook events and sync Page messages."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from django.utils import timezone
        from apps.ai_assistant.models import AIUsageLog, BusinessAISettings
        from apps.businesses.schema_manager import tenant_schema_context
        from apps.integrations.services.facebook_page_service import FacebookPageService
        from apps.integrations.services.meta_webhook_service import MetaWebhookService
        from apps.unified_inbox.models import WebhookEvent

        business = _get_business(request)
        if not business:
            return Response({'detail': 'No business selected.'}, status=400)

        is_manual = bool(request.data.get('manual'))
        sync_started_at = timezone.now()

        fb_conns = list(
            ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
                status=ChannelConnection.Status.CONNECTED,
            )
        )
        ig_ids = set(
            ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.INSTAGRAM,
                status=ChannelConnection.Status.CONNECTED,
            ).values_list('external_account_id', flat=True)
        )
        owned_external_ids = {str(c.external_account_id) for c in fb_conns if c.external_account_id} | {str(x) for x in ig_ids if x}

        webhooks_processed = 0
        conversations_created = 0
        messages_synced = 0
        ai_triggered = 0
        errors: list[str] = []

        # 1. Process any pending/failed Meta WebhookEvents belonging to this business
        with tenant_schema_context('public'):
            pending_events = list(
                WebhookEvent.objects.filter(
                    provider='meta',
                    processing_status__in=[
                        WebhookEvent.Status.RECEIVED,
                        WebhookEvent.Status.FAILED,
                    ],
                ).order_by('received_at')[:30]
            )
            for ev in pending_events:
                matches_business = (ev.business_id == business.pk)
                if not matches_business and ev.business_id is None and owned_external_ids:
                    entry_ids = {str(e.get('id', '')) for e in (ev.payload or {}).get('entry', []) if isinstance(e, dict)}
                    matches_business = bool(entry_ids & owned_external_ids)
                if not matches_business:
                    continue
                try:
                    MetaWebhookService.process_webhook_event(ev)
                    webhooks_processed += 1
                except Exception as exc:
                    errors.append(f"Webhook #{ev.pk}: {exc}")

        # 2. Pull recent Messenger conversations directly via Graph API for connected Pages
        for conn in fb_conns:
            try:
                res = FacebookPageService.sync_page_conversations(
                    conn,
                    retry_unreplied=is_manual,
                )
                conversations_created += res.get('conversations_created', 0)
                messages_synced += res.get('messages_synced', 0)
                ai_triggered += res.get('ai_triggered', 0)
            except Exception as exc:
                errors.append(f"{conn.display_name}: {exc}")

        # 3. Gather clear AI auto-reply diagnostics for the user
        from datetime import timedelta
        from apps.superadmin.models import PlatformAIProvider

        ai_settings = BusinessAISettings.get_for_business(business)
        ai_replies_sent = AIUsageLog.objects.filter(
            business=business,
            action_type=AIUsageLog.ActionType.AUTO_REPLY,
            success=True,
            created_at__gte=sync_started_at,
        ).count()
        latest_success_at = (
            AIUsageLog.objects.filter(
                business=business,
                action_type=AIUsageLog.ActionType.AUTO_REPLY,
                success=True,
            )
            .order_by('-created_at')
            .values_list('created_at', flat=True)
            .first()
        )
        err_qs = AIUsageLog.objects.filter(
            business=business,
            success=False,
            created_at__gte=timezone.now() - timedelta(minutes=15),
        ).exclude(error_message='')
        if latest_success_at and latest_success_at > sync_started_at - timedelta(minutes=15):
            err_qs = err_qs.filter(created_at__gt=latest_success_at)
        recent_ai_failures = list(err_qs.order_by('-created_at').values_list('error_message', flat=True)[:2])

        ai_warnings: list[str] = []
        if not ai_settings.is_enabled:
            ai_warnings.append("AI Assistant Engine is disabled in AI Assistant settings.")
        elif not ai_settings.auto_reply_enabled:
            ai_warnings.append("Auto-Reply is currently OFF. Enable 'Enable Autonomous Auto-Replies' in AI Assistant settings for automatic replies.")

        if not getattr(ai_settings, 'api_key_encrypted', ''):
            has_healthy_pool = PlatformAIProvider.objects.filter(is_active=True).exclude(
                health_status__in=[
                    PlatformAIProvider.HealthStatus.DOWN,
                    PlatformAIProvider.HealthStatus.QUOTA_EXCEEDED,
                ]
            ).exists()
            if not has_healthy_pool:
                ai_warnings.append("No healthy Platform AI key is active in Super Admin -> AI Intelligence (or add a Custom API Key in AI Assistant settings).")

        for msg_err in recent_ai_failures:
            if msg_err not in ai_warnings:
                ai_warnings.append(msg_err)

        return Response({
            'webhooks_processed': webhooks_processed,
            'conversations_created': conversations_created,
            'messages_synced': messages_synced,
            'ai_triggered': ai_triggered,
            'ai_replies_sent': ai_replies_sent,
            'ai_enabled': ai_settings.is_enabled,
            'auto_reply_enabled': ai_settings.auto_reply_enabled,
            'ai_warnings': ai_warnings,
            'errors': errors,
        })

