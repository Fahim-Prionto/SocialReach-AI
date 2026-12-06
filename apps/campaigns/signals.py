"""Signal handlers for campaign automation, opt-out detection, reply & conversion attribution."""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Q
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone

from apps.campaigns.models import Campaign, CampaignEvent, CampaignRecipient
from apps.crm.models import Lead, Sale
from apps.unified_inbox.models import Message

logger = logging.getLogger(__name__)


def _dispatch_campaign_event(business_id: int, event_type: str, payload: dict) -> None:
    """Dispatches campaign event to the automation engine."""
    try:
        from apps.campaigns.tasks import dispatch_campaign_automation_event
        from django.conf import settings
        always_eager = getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False)
        if always_eager:
            dispatch_campaign_automation_event(business_id, event_type, payload)
        else:
            try:
                dispatch_campaign_automation_event.delay(business_id, event_type, payload)
            except Exception:
                dispatch_campaign_automation_event(business_id, event_type, payload)
    except Exception as exc:
        logger.warning("Campaign automation dispatch failed: event=%s business=%s error=%s", event_type, business_id, exc)


def _extract_inbound_destination(conversation, contact) -> str:
    """Resolves canonical destination identifier (phone, PSID, or IGSID) for an inbound conversation."""
    ext_id = (getattr(conversation, 'external_conversation_id', '') or '').strip()
    if ext_id:
        return ext_id
    if not contact:
        return ''
    channel_type = getattr(conversation, 'channel_type', '')
    if channel_type == 'FACEBOOK':
        from apps.integrations.services.messenger_service import MessengerService
        psid = MessengerService._extract_psid_from_contact(contact)
        if psid:
            return psid
    elif channel_type == 'INSTAGRAM':
        from apps.integrations.services.instagram_service import InstagramService
        igsid = InstagramService._extract_igsid_from_contact(contact)
        if igsid:
            return igsid
    return (getattr(contact, 'phone_number', '') or '').strip()


@receiver(post_save, sender=Message)
def on_inbound_message_check_campaign(sender, instance: Message, created: bool, **kwargs):
    """
    Hooks inbound messages to:
    1. Automatically detect opt-out keywords and suppress recipients.
    2. Attribute customer replies reliably to recent campaign broadcasts.
    """
    if not created or instance.direction != Message.Direction.INBOUND:
        return

    text = (instance.text_content or '').strip()
    conversation = instance.conversation
    if not conversation:
        return

    business = conversation.business
    contact = conversation.contact
    destination = _extract_inbound_destination(conversation, contact)

    from apps.campaigns.services.compliance_service import CampaignComplianceService

    # 1. Opt-out check
    opted_out = CampaignComplianceService.check_and_process_opt_out(
        business=business,
        text_content=text,
        destination=destination,
        channel_type=conversation.channel_type,
        customer=getattr(contact, 'crm_customer', None) if contact else None,
        contact=contact,
    )

    if opted_out:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                business.id,
                'CAMPAIGN_OPT_OUT',
                {'destination': destination, 'text': text[:100]},
            )
        )
        return

    # 2. Reliable campaign reply attribution (7-day window, matching business + channel + contact/destination)
    seven_days_ago = timezone.now() - timedelta(days=7)
    match_q = Q()
    if contact:
        match_q |= Q(contact=contact)
    if destination:
        norm_dest = CampaignComplianceService.normalize_destination(destination, conversation.channel_type)
        match_q |= Q(destination__in={destination, norm_dest})
    if not match_q:
        return

    with transaction.atomic():
        recent_recipient = (
            CampaignRecipient.objects.select_for_update()
            .filter(
                business=business,
                channel_type=conversation.channel_type,
                status__in=[
                    CampaignRecipient.Status.SENT,
                    CampaignRecipient.Status.DELIVERED,
                    CampaignRecipient.Status.READ,
                ],
                sent_at__gte=seven_days_ago,
                has_replied=False,
            )
            .filter(match_q)
            .order_by('-sent_at')
            .first()
        )

        if recent_recipient:
            recent_recipient.has_replied = True
            recent_recipient.replied_at = timezone.now()
            recent_recipient.save(update_fields=['has_replied', 'replied_at', 'updated_at'])

            Campaign.objects.filter(id=recent_recipient.campaign_id).update(
                replied_count=F('replied_count') + 1
            )

            CampaignEvent.objects.create(
                business=business,
                campaign=recent_recipient.campaign,
                recipient=recent_recipient,
                event_type=CampaignEvent.EventType.REPLY,
                details={'message_id': instance.id, 'snippet': text[:100]},
            )

            camp_id = recent_recipient.campaign_id
            rec_id = recent_recipient.id
            transaction.on_commit(
                lambda: _dispatch_campaign_event(
                    business.id,
                    'CAMPAIGN_REPLY_RECEIVED',
                    {
                        'campaign_id': camp_id,
                        'recipient_id': rec_id,
                        'message_id': instance.id,
                        'text': text[:200],
                    },
                )
            )


@receiver(pre_save, sender=Campaign)
def on_campaign_pre_save(sender, instance: Campaign, **kwargs):
    """Track initial status for transition detection."""
    if instance.pk:
        try:
            prev = Campaign.objects.only('status').get(pk=instance.pk)
            instance._prev_status = prev.status
        except Campaign.DoesNotExist:
            instance._prev_status = None
    else:
        instance._prev_status = None


@receiver(post_save, sender=Campaign)
def on_campaign_post_save(sender, instance: Campaign, created: bool, **kwargs):
    """Dispatches automation events when campaign lifecycle state changes."""
    prev_status = getattr(instance, '_prev_status', None)

    if instance.status == Campaign.Status.SCHEDULED and prev_status != Campaign.Status.SCHEDULED:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                instance.business_id,
                'CAMPAIGN_SCHEDULED',
                {'campaign_id': instance.id, 'name': instance.name},
            )
        )
    elif instance.status == Campaign.Status.SENDING and prev_status != Campaign.Status.SENDING:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                instance.business_id,
                'CAMPAIGN_STARTED',
                {'campaign_id': instance.id, 'name': instance.name},
            )
        )
    elif instance.status == Campaign.Status.COMPLETED and prev_status != Campaign.Status.COMPLETED:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                instance.business_id,
                'CAMPAIGN_COMPLETED',
                {
                    'campaign_id': instance.id,
                    'name': instance.name,
                    'sent': instance.sent_count,
                    'delivered': instance.delivered_count,
                },
            )
        )
    elif instance.status == Campaign.Status.PAUSED and prev_status != Campaign.Status.PAUSED:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                instance.business_id,
                'CAMPAIGN_PAUSED',
                {'campaign_id': instance.id, 'name': instance.name},
            )
        )
    elif instance.status == Campaign.Status.CANCELLED and prev_status != Campaign.Status.CANCELLED:
        transaction.on_commit(
            lambda: _dispatch_campaign_event(
                instance.business_id,
                'CAMPAIGN_CANCELLED',
                {'campaign_id': instance.id, 'name': instance.name},
            )
        )


# ---------------------------------------------------------------------------
# CRM Lead Conversion & Sale Attribution Hooks
# ---------------------------------------------------------------------------

@receiver(pre_save, sender=Lead)
def on_lead_pre_save_track_conversion(sender, instance: Lead, **kwargs):
    if instance.pk:
        try:
            instance._prev_is_converted = Lead.objects.only('is_converted').get(pk=instance.pk).is_converted
        except Lead.DoesNotExist:
            instance._prev_is_converted = False
    else:
        instance._prev_is_converted = False


@receiver(post_save, sender=Lead)
def on_lead_converted_attribute_campaign(sender, instance: Lead, created: bool, **kwargs):
    prev_converted = getattr(instance, '_prev_is_converted', False)
    if instance.is_converted and not prev_converted:
        from apps.campaigns.services.analytics_service import CampaignAnalyticsService
        lead_id = instance.id
        transaction.on_commit(lambda: _safe_attribute_lead_conversion(lead_id))


def _safe_attribute_lead_conversion(lead_id: int) -> None:
    try:
        lead = Lead.objects.select_related('business', 'customer').filter(pk=lead_id).first()
        if lead and lead.is_converted:
            from apps.campaigns.services.analytics_service import CampaignAnalyticsService
            CampaignAnalyticsService.attribute_conversion(
                lead.business,
                customer=lead.customer,
                lead=lead,
            )
    except Exception as exc:
        logger.warning("Lead conversion campaign attribution error for lead #%d: %s", lead_id, exc)


@receiver(pre_save, sender=Sale)
def on_sale_pre_save_track_status(sender, instance: Sale, **kwargs):
    if instance.pk:
        try:
            instance._prev_sale_status = Sale.objects.only('status').get(pk=instance.pk).status
        except Sale.DoesNotExist:
            instance._prev_sale_status = None
    else:
        instance._prev_sale_status = None


@receiver(post_save, sender=Sale)
def on_sale_completed_attribute_campaign(sender, instance: Sale, created: bool, **kwargs):
    prev_status = getattr(instance, '_prev_sale_status', None)
    if instance.status == Sale.Status.COMPLETED and (created or prev_status != Sale.Status.COMPLETED):
        sale_id = instance.id
        transaction.on_commit(lambda: _safe_attribute_sale_conversion(sale_id))


def _safe_attribute_sale_conversion(sale_id: int) -> None:
    try:
        sale = Sale.objects.select_related('business', 'customer', 'lead').filter(pk=sale_id).first()
        if sale and sale.status == Sale.Status.COMPLETED:
            from apps.campaigns.services.analytics_service import CampaignAnalyticsService
            CampaignAnalyticsService.attribute_conversion(
                sale.business,
                customer=sale.customer,
                lead=sale.lead,
                sale=sale,
                amount=sale.total_amount,
            )
    except Exception as exc:
        logger.warning("Sale campaign attribution error for sale #%d: %s", sale_id, exc)
