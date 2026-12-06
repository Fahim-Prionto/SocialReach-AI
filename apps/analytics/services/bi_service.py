"""
Central Business Intelligence & Advanced Analytics Service for SocialReach AI.
Aggregates live, tenant-isolated metrics across Contacts, Unified Inbox, AI Assistant,
Campaigns, CRM/Sales, Automation, Content Studio, and Team Performance.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Optional

from django.core.cache import cache
from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import ExtractHour, TruncDate, TruncMonth
from django.utils import timezone

from apps.ai_assistant.models import (
    AIConversationState,
    AIFeedback,
    AIMessageAnalysis,
    AIUsageLog,
)
from apps.analytics.services.date_utils import DateWindow, get_business_tz, pct_change
from apps.automation.models import Workflow, WorkflowExecution
from apps.businesses.models import BusinessMembership
from apps.campaigns.models import (
    Campaign,
    CampaignConversionRecord,
    CampaignRecipient,
    CampaignSuppressionRecord,
)
from apps.contacts.models import Contact
from apps.content_studio.models import SocialPost, SocialPostInsight, SocialPostTarget
from apps.content_studio.services.analytics_service import ContentAnalyticsService
from apps.crm.models import (
    Customer,
    FollowUp,
    Invoice,
    Lead,
    Payment,
    PaymentReversal,
    Sale,
    SaleItem,
)
from apps.unified_inbox.models import Conversation, Message


class BusinessIntelligenceService:
    """Tenant-isolated, cache-backed Business Intelligence aggregation service."""

    CACHE_TTL_SECONDS = 120

    @classmethod
    def _cache_key(cls, business_id: int, section: str, window: DateWindow, extra: str = '') -> str:
        return (
            f"bi:v1:biz:{business_id}:{section}:{window.start_date.isoformat()}"
            f":{window.end_date.isoformat()}:{extra}"
        )

    @classmethod
    def invalidate_business_cache(cls, business_id: int, window: Optional[DateWindow] = None) -> None:
        if window:
            for sec in (
                'overview', 'customers', 'inbox', 'ai',
                'campaigns', 'crm', 'automation', 'social', 'team',
            ):
                cache.delete(cls._cache_key(business_id, sec, window))

    # ── 1. Overview ────────────────────────────────────────────────────────────
    @classmethod
    def get_overview_metrics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'overview', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        # Customers (CRM Customer + Contacts)
        total_customers = Customer.objects.filter(business=business).count()
        new_customers = Customer.objects.filter(
            business=business, created_at__range=(window.start_dt, window.end_dt)
        ).count()
        prev_new_customers = Customer.objects.filter(
            business=business, created_at__range=(window.prev_start_dt, window.prev_end_dt)
        ).count()
        total_contacts = Contact.objects.filter(business=business).count()

        # Conversations & Messages
        total_conversations = Conversation.objects.filter(business=business).count()
        active_conversations = Conversation.objects.filter(
            business=business,
            status__in=[Conversation.Status.OPEN, Conversation.Status.PENDING],
        ).count()
        period_conversations = Conversation.objects.filter(
            business=business, created_at__range=(window.start_dt, window.end_dt)
        ).count()
        prev_conversations = Conversation.objects.filter(
            business=business, created_at__range=(window.prev_start_dt, window.prev_end_dt)
        ).count()
        total_messages = Message.objects.filter(
            business=business, created_at__range=(window.start_dt, window.end_dt)
        ).count()

        # Avg response time & AI vs Human handling
        inbox_stats = cls.get_inbox_analytics(business, window, use_cache=use_cache)
        ai_stats = cls.get_ai_analytics(business, window, use_cache=use_cache)

        # Leads & Sales & Revenue
        crm_stats = cls.get_crm_analytics(business, window, use_cache=use_cache)
        prev_sales_agg = Sale.objects.filter(
            business=business,
            sale_date__range=(window.prev_start_date, window.prev_end_date),
        ).exclude(status=Sale.Status.CANCELLED).aggregate(total=Sum('total_amount'))
        prev_booked_sales = prev_sales_agg['total'] or Decimal('0.00')

        # Campaigns
        camp_stats = cls.get_campaign_analytics(business, window, use_cache=use_cache)

        # Published Social Posts
        published_posts = SocialPostTarget.objects.filter(
            business=business,
            status=SocialPostTarget.TargetStatus.PUBLISHED,
            published_at__range=(window.start_dt, window.end_dt),
        ).count()

        data = {
            'total_customers': total_customers,
            'total_contacts': total_contacts,
            'new_customers': new_customers,
            'new_customers_delta': pct_change(new_customers, prev_new_customers),
            'total_conversations': total_conversations,
            'active_conversations': active_conversations,
            'period_conversations': period_conversations,
            'conversations_delta': pct_change(period_conversations, prev_conversations),
            'total_messages': total_messages,
            'avg_first_response_minutes': inbox_stats['avg_first_response_minutes'],
            'ai_handled_conversations': ai_stats['ai_handled_conversations'],
            'human_handled_conversations': ai_stats['human_handled_conversations'],
            'leads_generated': crm_stats['new_leads'],
            'leads_converted': crm_stats['converted_leads'],
            'total_sales_count': crm_stats['total_sales_count'],
            'booked_sales': crm_stats['booked_sales'],
            'booked_sales_delta': pct_change(crm_stats['booked_sales'], prev_booked_sales),
            'net_collected_revenue': crm_stats['net_collected'],
            'outstanding_payments': crm_stats['outstanding_receivables'],
            'campaign_accepted': camp_stats['accepted_messages'],
            'campaign_delivered': camp_stats['delivered_messages'],
            'published_social_posts': published_posts,
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 2. Customer Analytics ──────────────────────────────────────────────────
    @classmethod
    def get_customer_analytics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'customers', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        contacts_qs = Contact.objects.filter(business=business)
        customers_qs = Customer.objects.filter(business=business)
        new_customers = customers_qs.filter(created_at__range=(window.start_dt, window.end_dt))

        _, tz = get_business_tz(business)
        daily_growth = list(
            new_customers.annotate(day=TruncDate('created_at', tzinfo=tz))
            .values('day')
            .annotate(count=Count('id'))
            .order_by('day')
        )
        top_customers = list(
            Sale.objects.filter(
                business=business,
                sale_date__range=(window.start_date, window.end_date),
            )
            .exclude(status=Sale.Status.CANCELLED)
            .values('customer_id', 'customer__full_name')
            .annotate(total_spent=Sum('total_amount'), orders=Count('id'))
            .order_by('-total_spent')[:10]
        )

        data = {
            'total_customers': customers_qs.count(),
            'active_customers': customers_qs.filter(status=Customer.Status.ACTIVE).count(),
            'new_customers': new_customers.count(),
            'total_contacts': contacts_qs.count(),
            'opted_out_contacts': CampaignSuppressionRecord.objects.filter(business=business, is_active=True).count(),
            'daily_growth': [
                {'date': r['day'].isoformat(), 'count': r['count']} for r in daily_growth if r['day']
            ],
            'top_customers': top_customers,
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 3. Inbox Analytics ─────────────────────────────────────────────────────
    @classmethod
    def get_inbox_analytics(
        cls,
        business,
        window: DateWindow,
        channel: str = '',
        assigned_to_id: Optional[int] = None,
        status: str = '',
        use_cache: bool = True,
    ) -> dict[str, Any]:
        extra = f"ch={channel}:u={assigned_to_id or ''}:st={status}"
        ck = cls._cache_key(business.id, 'inbox', window, extra=extra)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        conv_qs = Conversation.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        msg_qs = Message.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        if channel:
            conv_qs = conv_qs.filter(channel_type=channel)
            msg_qs = msg_qs.filter(conversation__channel_type=channel)
        if assigned_to_id:
            conv_qs = conv_qs.filter(assigned_to_id=assigned_to_id)
            msg_qs = msg_qs.filter(conversation__assigned_to_id=assigned_to_id)
        if status:
            conv_qs = conv_qs.filter(status=status)

        status_counts = {
            r['status']: r['total']
            for r in conv_qs.values('status').annotate(total=Count('id'))
        }
        channel_counts = list(
            conv_qs.values('channel_type').annotate(total=Count('id')).order_by('-total')
        )

        # Response time calculation from actual inbound/outbound messages (bounded)
        convs_for_rt = list(conv_qs.only('id', 'created_at', 'updated_at', 'status')[:500])
        conv_ids = [c.id for c in convs_for_rt]
        first_inbound: dict[int, Any] = {}
        first_outbound: dict[int, Any] = {}
        if conv_ids:
            msgs = (
                Message.objects.filter(
                    business=business,
                    conversation_id__in=conv_ids,
                )
                .only('conversation_id', 'direction', 'created_at')
                .order_by('created_at')
            )
            for m in msgs:
                if m.direction == Message.Direction.INBOUND and m.conversation_id not in first_inbound:
                    first_inbound[m.conversation_id] = m.created_at
                elif (
                    m.direction == Message.Direction.OUTBOUND
                    and m.conversation_id in first_inbound
                    and m.conversation_id not in first_outbound
                    and m.created_at >= first_inbound[m.conversation_id]
                ):
                    first_outbound[m.conversation_id] = m.created_at

        rt_seconds = [
            (first_outbound[cid] - first_inbound[cid]).total_seconds()
            for cid in first_outbound
        ]
        avg_first_response_minutes: Optional[float] = (
            round((sum(rt_seconds) / len(rt_seconds)) / 60.0, 2) if rt_seconds else None
        )
        unresponded_count = max(0, len(first_inbound) - len(first_outbound))

        res_seconds = [
            (c.updated_at - c.created_at).total_seconds()
            for c in convs_for_rt
            if c.status in (Conversation.Status.RESOLVED, Conversation.Status.CLOSED)
            and c.updated_at >= c.created_at
        ]
        avg_resolution_hours: Optional[float] = (
            round((sum(res_seconds) / len(res_seconds)) / 3600.0, 2) if res_seconds else None
        )

        _, tz = get_business_tz(business)
        daily_trends = list(
            conv_qs.annotate(day=TruncDate('created_at', tzinfo=tz))
            .values('day')
            .annotate(total=Count('id'))
            .order_by('day')
        )
        peak_hours_raw = list(
            msg_qs.annotate(hour=ExtractHour('created_at', tzinfo=tz))
            .values('hour')
            .annotate(total=Count('id'))
            .order_by('hour')
        )

        data = {
            'total_conversations': conv_qs.count(),
            'open_conversations': status_counts.get(Conversation.Status.OPEN, 0),
            'pending_conversations': status_counts.get(Conversation.Status.PENDING, 0),
            'resolved_conversations': status_counts.get(Conversation.Status.RESOLVED, 0),
            'closed_conversations': status_counts.get(Conversation.Status.CLOSED, 0),
            'unassigned_conversations': conv_qs.filter(assigned_to__isnull=True).count(),
            'incoming_messages': msg_qs.filter(direction=Message.Direction.INBOUND).count(),
            'outgoing_messages': msg_qs.filter(direction=Message.Direction.OUTBOUND).count(),
            'avg_first_response_minutes': avg_first_response_minutes,
            'responded_conversations_count': len(rt_seconds),
            'unresponded_conversations_count': unresponded_count,
            'avg_resolution_hours': avg_resolution_hours,
            'by_channel': channel_counts,
            'daily_trends': [
                {'date': r['day'].isoformat(), 'total': r['total']} for r in daily_trends if r['day']
            ],
            'peak_hours': [
                {'hour': int(r['hour']), 'total': r['total']} for r in peak_hours_raw if r['hour'] is not None
            ],
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 4. AI Analytics ────────────────────────────────────────────────────────
    @classmethod
    def get_ai_analytics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'ai', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        logs_qs = AIUsageLog.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        total_calls = logs_qs.count()
        failed_calls = logs_qs.filter(success=False).count()
        ai_generated_replies = logs_qs.filter(
            action_type=AIUsageLog.ActionType.AUTO_REPLY, success=True
        ).count()
        ai_assisted_replies = logs_qs.filter(
            action_type=AIUsageLog.ActionType.SUGGESTION, success=True
        ).count()

        agg = logs_qs.aggregate(
            total_tokens=Sum('total_tokens'),
            total_cost=Sum('cost_usd'),
        )

        # Conversation handling classification based on stored states & messages
        ai_active_conv_ids = set(
            AIConversationState.objects.filter(
                business=business,
                mode=AIConversationState.ControlMode.AI_ACTIVE,
                conversation__created_at__range=(window.start_dt, window.end_dt),
            ).values_list('conversation_id', flat=True)
        )
        human_msg_conv_ids = set(
            Message.objects.filter(
                business=business,
                conversation_id__in=ai_active_conv_ids,
                sender_type=Message.SenderType.TEAM_MEMBER,
            ).values_list('conversation_id', flat=True)
        ) if ai_active_conv_ids else set()
        auto_reply_conv_ids = set(
            logs_qs.filter(
                action_type=AIUsageLog.ActionType.AUTO_REPLY,
                success=True,
                conversation_id__in=ai_active_conv_ids,
            ).values_list('conversation_id', flat=True)
        ) if ai_active_conv_ids else set()

        ai_handled_conversations = len(auto_reply_conv_ids - human_msg_conv_ids)
        human_handoffs = AIConversationState.objects.filter(
            business=business,
            mode__in=[
                AIConversationState.ControlMode.HANDOVER_REQUESTED,
                AIConversationState.ControlMode.HUMAN_ACTIVE,
            ],
            updated_at__range=(window.start_dt, window.end_dt),
        ).count()
        total_period_convs = Conversation.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        ).count()
        human_handled_conversations = max(0, total_period_convs - ai_handled_conversations)

        fb_qs = AIFeedback.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        fb_counts = {
            r['rating']: r['total']
            for r in fb_qs.values('rating').annotate(total=Count('id'))
        }

        by_model = list(
            logs_qs.values('provider', 'model')
            .annotate(
                calls=Count('id'),
                tokens=Sum('total_tokens'),
                cost=Sum('cost_usd'),
            )
            .order_by('-calls')
        )
        _, tz = get_business_tz(business)
        usage_by_date = list(
            logs_qs.annotate(day=TruncDate('created_at', tzinfo=tz))
            .values('day')
            .annotate(calls=Count('id'), tokens=Sum('total_tokens'), cost=Sum('cost_usd'))
            .order_by('day')
        )

        analyses_qs = AIMessageAnalysis.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        intent_dist = list(
            analyses_qs.exclude(detected_intent='')
            .values('detected_intent')
            .annotate(total=Count('id'))
            .order_by('-total')[:10]
        )
        sentiment_dist = list(
            analyses_qs.exclude(detected_sentiment='')
            .values('detected_sentiment')
            .annotate(total=Count('id'))
            .order_by('-total')
        )
        avg_conf = analyses_qs.aggregate(avg_c=Avg('intent_confidence'))['avg_c']

        data = {
            'total_calls': total_calls,
            'failed_calls': failed_calls,
            'failure_rate': round((failed_calls / total_calls) * 100.0, 2) if total_calls else 0.0,
            'ai_generated_replies': ai_generated_replies,
            'ai_assisted_replies': ai_assisted_replies,
            'ai_handled_conversations': ai_handled_conversations,
            'human_handled_conversations': human_handled_conversations,
            'human_handoffs': human_handoffs,
            'feedback_helpful': fb_counts.get(AIFeedback.Rating.HELPFUL, 0),
            'feedback_unhelpful': fb_counts.get(AIFeedback.Rating.UNHELPFUL, 0),
            'feedback_edited': fb_counts.get(AIFeedback.Rating.EDITED, 0),
            'total_tokens': agg['total_tokens'] or 0,
            'estimated_cost_usd': agg['total_cost'] or Decimal('0.000000'),
            'by_model': by_model,
            'usage_by_date': [
                {
                    'date': r['day'].isoformat(),
                    'calls': r['calls'],
                    'tokens': r['tokens'] or 0,
                    'cost': float(r['cost'] or 0),
                }
                for r in usage_by_date if r['day']
            ],
            'intent_distribution': intent_dist,
            'sentiment_distribution': sentiment_dist,
            'avg_intent_confidence': round(float(avg_conf), 3) if avg_conf is not None else None,
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 5. Campaign Analytics ──────────────────────────────────────────────────
    @classmethod
    def get_campaign_analytics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'campaigns', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        camps_qs = Campaign.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        )
        camp_statuses = {
            r['status']: r['total']
            for r in camps_qs.values('status').annotate(total=Count('id'))
        }

        rec_qs = CampaignRecipient.objects.filter(
            business=business,
            campaign__created_at__range=(window.start_dt, window.end_dt),
        )
        rec_statuses = {
            r['status']: r['total']
            for r in rec_qs.values('status').annotate(total=Count('id'))
        }

        accepted = (
            rec_statuses.get(CampaignRecipient.Status.SENT, 0)
            + rec_statuses.get(CampaignRecipient.Status.DELIVERED, 0)
            + rec_statuses.get(CampaignRecipient.Status.READ, 0)
        )
        delivered = (
            rec_statuses.get(CampaignRecipient.Status.DELIVERED, 0)
            + rec_statuses.get(CampaignRecipient.Status.READ, 0)
        )
        read_count = rec_statuses.get(CampaignRecipient.Status.READ, 0)
        opted_out = rec_qs.filter(exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT).count()
        suppressed = CampaignSuppressionRecord.objects.filter(business=business, is_active=True).count()
        conversions = CampaignConversionRecord.objects.filter(
            business=business,
            attributed_at__range=(window.start_dt, window.end_dt),
        ).aggregate(count=Count('id'), revenue=Sum('revenue_amount'))

        data = {
            'total_campaigns': camps_qs.count(),
            'draft_campaigns': camp_statuses.get(Campaign.Status.DRAFT, 0),
            'scheduled_campaigns': camp_statuses.get(Campaign.Status.SCHEDULED, 0),
            'sending_campaigns': camp_statuses.get(Campaign.Status.SENDING, 0),
            'completed_campaigns': camp_statuses.get(Campaign.Status.COMPLETED, 0),
            'failed_campaigns': camp_statuses.get(Campaign.Status.FAILED, 0),
            'eligible_recipients': rec_qs.exclude(status=CampaignRecipient.Status.SKIPPED).count(),
            'accepted_messages': accepted,
            'delivered_messages': delivered,
            'read_messages': read_count,
            'failed_messages': rec_statuses.get(CampaignRecipient.Status.FAILED, 0),
            'skipped_messages': rec_statuses.get(CampaignRecipient.Status.SKIPPED, 0),
            'opt_outs': opted_out,
            'active_suppressions': suppressed,
            'conversion_count': conversions['count'] or 0,
            'conversion_revenue': conversions['revenue'] or Decimal('0.00'),
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 6. CRM & Sales Analytics ───────────────────────────────────────────────
    @classmethod
    def get_crm_analytics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'crm', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        total_customers = Customer.objects.filter(business=business).count()
        new_customers = Customer.objects.filter(
            business=business, created_at__range=(window.start_dt, window.end_dt)
        ).count()

        leads_qs = Lead.objects.filter(
            business=business, created_at__range=(window.start_dt, window.end_dt)
        )
        new_leads = leads_qs.count()
        converted_leads = leads_qs.filter(is_converted=True).count()
        conversion_rate = round((converted_leads / new_leads) * 100.0, 2) if new_leads else 0.0

        leads_by_source = list(
            leads_qs.values('source__name').annotate(total=Count('id')).order_by('-total')
        )
        leads_by_stage = list(
            leads_qs.values('stage__name').annotate(total=Count('id'), value=Sum('estimated_value')).order_by('-total')
        )

        sales_qs = Sale.objects.filter(
            business=business,
            sale_date__range=(window.start_date, window.end_date),
        ).exclude(status=Sale.Status.CANCELLED)

        sales_agg = sales_qs.aggregate(
            cnt=Count('id'),
            subtotal=Sum('subtotal'),
            discount=Sum('discount_amount'),
            tax=Sum('tax_amount'),
            booked=Sum('total_amount'),
            due=Sum('due_amount'),
        )
        booked_sales = sales_agg['booked'] or Decimal('0.00')
        gross_sales = sales_agg['subtotal'] or Decimal('0.00')
        net_sales = gross_sales - (sales_agg['discount'] or Decimal('0.00'))
        outstanding_receivables = sales_agg['due'] or Decimal('0.00')

        invoiced_amount = Invoice.objects.filter(
            business=business,
            issue_date__range=(window.start_date, window.end_date),
        ).exclude(status=Invoice.Status.CANCELLED).aggregate(
            total=Sum('total_amount')
        )['total'] or Decimal('0.00')

        collected_cash = Payment.objects.filter(
            business=business,
            payment_date__range=(window.start_date, window.end_date),
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

        refunds_reversals = PaymentReversal.objects.filter(
            business=business,
            created_at__range=(window.start_dt, window.end_dt),
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

        net_collected = max(Decimal('0.00'), collected_cash - refunds_reversals)
        partial_payments_count = sales_qs.filter(paid_amount__gt=Decimal('0.00'), due_amount__gt=Decimal('0.00')).count()

        sales_by_employee = list(
            sales_qs.values('salesperson_id', 'salesperson__email', 'salesperson__first_name', 'salesperson__last_name')
            .annotate(orders=Count('id'), total=Sum('total_amount'))
            .order_by('-total')[:10]
        )
        product_perf = list(
            SaleItem.objects.filter(
                sale__business=business,
                sale__sale_date__range=(window.start_date, window.end_date),
            )
            .exclude(sale__status=Sale.Status.CANCELLED)
            .values('name')
            .annotate(qty=Sum('quantity'), revenue=Sum('line_total'))
            .order_by('-revenue')[:10]
        )
        monthly_revenue = list(
            Payment.objects.filter(business=business)
            .annotate(month=TruncMonth('payment_date'))
            .values('month')
            .annotate(collected=Sum('amount'))
            .order_by('month')[:12]
        )

        data = {
            'total_customers': total_customers,
            'new_customers': new_customers,
            'new_leads': new_leads,
            'converted_leads': converted_leads,
            'conversion_rate': conversion_rate,
            'leads_by_source': leads_by_source,
            'leads_by_stage': leads_by_stage,
            'total_sales_count': sales_agg['cnt'] or 0,
            'gross_sales': gross_sales,
            'net_sales': net_sales,
            'booked_sales': booked_sales,
            'invoiced_amount': invoiced_amount,
            'collected_cash': collected_cash,
            'refunds_reversals': refunds_reversals,
            'net_collected': net_collected,
            'outstanding_receivables': outstanding_receivables,
            'partial_payments_count': partial_payments_count,
            'sales_by_employee': sales_by_employee,
            'product_performance': product_perf,
            'monthly_revenue': [
                {'month': r['month'].strftime('%Y-%m'), 'collected': float(r['collected'] or 0)}
                for r in monthly_revenue if r['month']
            ],
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 7. Automation Analytics ────────────────────────────────────────────────
    @classmethod
    def get_automation_analytics(cls, business, window: DateWindow, use_cache: bool = True) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'automation', window)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        wf_qs = Workflow.objects.filter(business=business, is_template=False)
        wf_statuses = {
            r['status']: r['total']
            for r in wf_qs.values('status').annotate(total=Count('id'))
        }

        exec_qs = WorkflowExecution.objects.filter(
            business=business,
            started_at__range=(window.start_dt, window.end_dt),
        )
        exec_statuses = {
            r['status']: r['total']
            for r in exec_qs.values('status').annotate(total=Count('id'))
        }

        completed_execs = list(
            exec_qs.filter(status=WorkflowExecution.Status.COMPLETED, completed_at__isnull=False)
            .only('started_at', 'completed_at')[:500]
        )
        avg_duration_seconds: Optional[float] = (
            round(
                sum((e.completed_at - e.started_at).total_seconds() for e in completed_execs)
                / len(completed_execs),
                2,
            )
            if completed_execs
            else None
        )

        top_workflows = list(
            exec_qs.values('workflow_id', 'workflow__name')
            .annotate(runs=Count('id'))
            .order_by('-runs')[:10]
        )
        failure_reasons = list(
            exec_qs.filter(status=WorkflowExecution.Status.FAILED)
            .exclude(error_summary='')
            .values('error_summary')
            .annotate(total=Count('id'))
            .order_by('-total')[:10]
        )
        handoffs = AIConversationState.objects.filter(
            business=business,
            mode=AIConversationState.ControlMode.HANDOVER_REQUESTED,
            handover_at__range=(window.start_dt, window.end_dt),
        ).count()

        data = {
            'total_workflows': wf_qs.count(),
            'active_workflows': wf_statuses.get(Workflow.Status.ACTIVE, 0),
            'paused_workflows': wf_statuses.get(Workflow.Status.PAUSED, 0),
            'total_executions': exec_qs.count(),
            'successful_executions': exec_statuses.get(WorkflowExecution.Status.COMPLETED, 0),
            'failed_executions': exec_statuses.get(WorkflowExecution.Status.FAILED, 0),
            'pending_executions': (
                exec_statuses.get(WorkflowExecution.Status.PENDING, 0)
                + exec_statuses.get(WorkflowExecution.Status.RUNNING, 0)
                + exec_statuses.get(WorkflowExecution.Status.WAITING, 0)
            ),
            'avg_execution_seconds': avg_duration_seconds,
            'top_workflows': top_workflows,
            'failure_reasons': failure_reasons,
            'human_handoffs': handoffs,
        }
        cache.set(ck, data, cls.CACHE_TTL_SECONDS)
        return data

    # ── 8. Social Media / Content Studio Analytics ─────────────────────────────
    @classmethod
    def get_social_media_analytics(
        cls, business, window: DateWindow, platform: str = '', use_cache: bool = True
    ) -> dict[str, Any]:
        ck = cls._cache_key(business.id, 'social', window, extra=f"pl={platform}")
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        report = ContentAnalyticsService.get_analytics_report(
            business=business,
            days=window.days_count,
            platform=platform,
        )
        by_category = list(
            SocialPost.objects.filter(
                business=business,
                created_at__range=(window.start_dt, window.end_dt),
            )
            .values('category__name')
            .annotate(total=Count('id'))
            .order_by('-total')
        )
        report['by_category'] = by_category
        cache.set(ck, report, cls.CACHE_TTL_SECONDS)
        return report

    # ── 9. Team Performance Analytics ──────────────────────────────────────────
    @classmethod
    def get_team_performance(
        cls,
        business,
        window: DateWindow,
        viewing_user=None,
        can_view_all: bool = True,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        scope_key = 'all' if can_view_all else f"u={getattr(viewing_user, 'id', 0)}"
        ck = cls._cache_key(business.id, 'team', window, extra=scope_key)
        if use_cache:
            cached = cache.get(ck)
            if cached is not None:
                return cached

        memberships = BusinessMembership.objects.filter(
            business=business,
            status=BusinessMembership.Status.ACTIVE,
        ).select_related('user')

        if not can_view_all and viewing_user is not None:
            memberships = memberships.filter(user=viewing_user)

        today = timezone.now().date()
        rows: list[dict[str, Any]] = []
        for m in memberships:
            u = m.user
            convs_assigned = Conversation.objects.filter(
                business=business,
                assigned_to=u,
                created_at__range=(window.start_dt, window.end_dt),
            )
            convs_resolved = convs_assigned.filter(
                status__in=[Conversation.Status.RESOLVED, Conversation.Status.CLOSED]
            ).count()
            leads_assigned = Lead.objects.filter(
                business=business,
                assigned_to=u,
                created_at__range=(window.start_dt, window.end_dt),
            )
            sales_agg = Sale.objects.filter(
                business=business,
                salesperson=u,
                sale_date__range=(window.start_date, window.end_date),
            ).exclude(status=Sale.Status.CANCELLED).aggregate(cnt=Count('id'), total=Sum('total_amount'))

            followups_done = FollowUp.objects.filter(
                business=business,
                assigned_to=u,
                status=FollowUp.Status.COMPLETED,
                completed_at__range=(window.start_dt, window.end_dt),
            ).count()
            followups_overdue = FollowUp.objects.filter(
                business=business,
                assigned_to=u,
                status=FollowUp.Status.PENDING,
                scheduled_date__lt=today,
            ).count()

            rows.append({
                'user_id': u.id,
                'name': u.get_full_name() or u.email,
                'email': u.email,
                'role': m.role,
                'conversations_assigned': convs_assigned.count(),
                'conversations_resolved': convs_resolved,
                'leads_assigned': leads_assigned.count(),
                'leads_converted': leads_assigned.filter(is_converted=True).count(),
                'sales_count': sales_agg['cnt'] or 0,
                'sales_revenue': sales_agg['total'] or Decimal('0.00'),
                'followups_completed': followups_done,
                'followups_overdue': followups_overdue,
            })

        cache.set(ck, rows, cls.CACHE_TTL_SECONDS)
        return rows
