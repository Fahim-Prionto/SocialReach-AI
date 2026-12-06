"""Campaign performance reporting, funnel analytics, and delivery metrics service."""
from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.db import IntegrityError, transaction
from django.db.models import Sum, Count, F, Q
from django.utils import timezone

from apps.campaigns.models import (
    Campaign,
    CampaignConversionRecord,
    CampaignEvent,
    CampaignRecipient,
)

logger = logging.getLogger(__name__)


class CampaignAnalyticsService:
    """Computes delivery metrics, performance funnels, and channel breakdowns."""

    @classmethod
    def get_dashboard_summary(cls, business) -> Dict[str, Any]:
        """Returns aggregate campaign performance metrics for the Business Admin dashboard."""
        qs = Campaign.objects.filter(business=business)

        total_campaigns = qs.count()
        draft_count = qs.filter(status=Campaign.Status.DRAFT).count()
        scheduled_count = qs.filter(status=Campaign.Status.SCHEDULED).count()
        active_count = qs.filter(status=Campaign.Status.SENDING).count()
        completed_count = qs.filter(status=Campaign.Status.COMPLETED).count()
        cancelled_count = qs.filter(status=Campaign.Status.CANCELLED).count()

        aggregates = qs.aggregate(
            recipients=Sum('total_recipients'),
            sent=Sum('sent_count'),
            delivered=Sum('delivered_count'),
            read=Sum('read_count'),
            failed=Sum('failed_count'),
            replied=Sum('replied_count'),
            opted_out=Sum('opted_out_count'),
            conversions=Sum('conversion_count'),
            revenue=Sum('total_revenue'),
        )

        sent_count = aggregates['sent'] or 0
        delivered_count = aggregates['delivered'] or 0
        read_count = aggregates['read'] or 0
        replied_count = aggregates['replied'] or 0
        failed_count = aggregates['failed'] or 0
        conversion_count = aggregates['conversions'] or 0

        delivery_rate = ((Decimal(delivered_count) / Decimal(sent_count)) * Decimal('100.00')).quantize(Decimal('0.01')) if sent_count > 0 else Decimal('0.00')
        read_rate = ((Decimal(read_count) / Decimal(delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01')) if delivered_count > 0 else Decimal('0.00')
        reply_rate = ((Decimal(replied_count) / Decimal(delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01')) if delivered_count > 0 else Decimal('0.00')
        conversion_rate = ((Decimal(conversion_count) / Decimal(delivered_count)) * Decimal('100.00')).quantize(Decimal('0.01')) if delivered_count > 0 else Decimal('0.00')

        return {
            'total_campaigns': total_campaigns,
            'draft_count': draft_count,
            'scheduled_count': scheduled_count,
            'active_count': active_count,
            'completed_count': completed_count,
            'cancelled_count': cancelled_count,
            'total_recipients': aggregates['recipients'] or 0,
            'sent_count': sent_count,
            'delivered_count': delivered_count,
            'read_count': read_count,
            'failed_count': failed_count,
            'replied_count': replied_count,
            'opted_out_count': aggregates['opted_out'] or 0,
            'conversion_count': conversion_count,
            'total_revenue': aggregates['revenue'] or Decimal('0.00'),
            'delivery_rate': delivery_rate,
            'read_rate': read_rate,
            'reply_rate': reply_rate,
            'conversion_rate': conversion_rate,
        }

    @classmethod
    def get_channel_breakdown(cls, business) -> List[Dict[str, Any]]:
        """Computes performance grouped by channel connection type."""
        qs = Campaign.objects.filter(business=business).values('channel_type').annotate(
            total=Count('id'),
            sent=Sum('sent_count'),
            delivered=Sum('delivered_count'),
            read=Sum('read_count'),
            failed=Sum('failed_count'),
            replied=Sum('replied_count'),
        ).order_by('-total')

        results = []
        for row in qs:
            sent = row['sent'] or 0
            deliv = row['delivered'] or 0
            deliv_rate = (deliv / sent * 100) if sent > 0 else 0
            results.append({
                'channel_type': row['channel_type'],
                'campaign_count': row['total'],
                'sent_count': sent,
                'delivered_count': deliv,
                'read_count': row['read'] or 0,
                'replied_count': row['replied'] or 0,
                'delivery_rate': round(deliv_rate, 1),
            })
        return results

    @classmethod
    def get_campaign_funnel(cls, campaign: Campaign) -> Dict[str, Any]:
        """Returns step-by-step funnel data for an individual campaign."""
        targeted = campaign.total_recipients
        eligible = campaign.eligible_recipients
        sent = campaign.sent_count
        delivered = campaign.delivered_count
        read = campaign.read_count
        replied = campaign.replied_count
        converted = campaign.conversion_count

        return {
            'steps': [
                {'name': 'Targeted Audience', 'count': targeted, 'percent': 100.0},
                {'name': 'Eligible for Send', 'count': eligible, 'percent': round((eligible / targeted * 100), 1) if targeted > 0 else 0},
                {'name': 'Provider Accepted (Sent)', 'count': sent, 'percent': round((sent / eligible * 100), 1) if eligible > 0 else 0},
                {'name': 'Confirmed Delivered', 'count': delivered, 'percent': round((delivered / sent * 100), 1) if sent > 0 else 0},
                {'name': 'Read / Opened', 'count': read, 'percent': round((read / delivered * 100), 1) if delivered > 0 else 0},
                {'name': 'Replies Received', 'count': replied, 'percent': round((replied / delivered * 100), 1) if delivered > 0 else 0},
                {'name': 'Conversions', 'count': converted, 'percent': round((converted / delivered * 100), 1) if delivered > 0 else 0},
            ]
        }

    @classmethod
    def attribute_conversion(
        cls,
        business,
        *,
        customer=None,
        lead=None,
        sale=None,
        amount: Decimal = Decimal('0.00'),
        window_days: int = 30,
    ) -> Optional[CampaignConversionRecord]:
        """
        Attributes a CRM lead conversion or completed sale to the most recent eligible
        campaign touch within *window_days*.
        Prevents duplicate conversions via database UniqueConstraints on (campaign, lead) and (campaign, sale).
        If no reliable touch exists inside the window, returns None without inventing attribution.
        """
        cutoff = timezone.now() - timedelta(days=window_days)
        recipient_qs = CampaignRecipient.objects.filter(
            business=business,
            status__in=[
                CampaignRecipient.Status.SENT,
                CampaignRecipient.Status.DELIVERED,
                CampaignRecipient.Status.READ,
            ],
            sent_at__gte=cutoff,
        )

        match_q = Q()
        if lead is not None:
            match_q |= Q(lead=lead)
        if customer is not None:
            match_q |= Q(customer=customer)
            if getattr(customer, 'contact_id', None):
                match_q |= Q(contact_id=customer.contact_id)
        if lead is not None and getattr(lead, 'contact_id', None):
            match_q |= Q(contact_id=lead.contact_id)

        if not match_q:
            return None

        recent_recipient = recipient_qs.filter(match_q).order_by('-sent_at').first()
        if not recent_recipient:
            return None

        conv_type = (
            CampaignConversionRecord.ConversionType.SALE_CREATED
            if sale is not None
            else CampaignConversionRecord.ConversionType.LEAD_CONVERTED
        )
        revenue = Decimal(amount or Decimal('0.00'))

        try:
            with transaction.atomic():
                # Lock recipient row to prevent double conversion metrics
                locked_rec = CampaignRecipient.objects.select_for_update().get(pk=recent_recipient.pk)
                record = CampaignConversionRecord.objects.create(
                    business=business,
                    campaign_id=locked_rec.campaign_id,
                    recipient=locked_rec,
                    customer=customer or locked_rec.customer,
                    lead=lead or locked_rec.lead,
                    sale=sale,
                    conversion_type=conv_type,
                    revenue_amount=revenue,
                    attribution_method=f'LAST_TOUCH_{window_days}D',
                )
                first_conversion = not locked_rec.has_converted
                locked_rec.has_converted = True
                locked_rec.converted_at = locked_rec.converted_at or timezone.now()
                locked_rec.conversion_value = (locked_rec.conversion_value or Decimal('0.00')) + revenue
                locked_rec.save(update_fields=['has_converted', 'converted_at', 'conversion_value', 'updated_at'])

                update_kwargs = {'total_revenue': F('total_revenue') + revenue}
                if first_conversion or sale is not None:
                    update_kwargs['conversion_count'] = F('conversion_count') + 1
                Campaign.objects.filter(id=locked_rec.campaign_id).update(**update_kwargs)

                CampaignEvent.objects.create(
                    business=business,
                    campaign_id=locked_rec.campaign_id,
                    recipient=locked_rec,
                    event_type=CampaignEvent.EventType.CONVERSION,
                    details={
                        'conversion_type': conv_type,
                        'revenue': str(revenue),
                        'lead_id': getattr(lead, 'id', None),
                        'sale_id': getattr(sale, 'id', None),
                    },
                )
                return record
        except IntegrityError:
            # Idempotent: already attributed this lead/sale to this campaign
            return None
