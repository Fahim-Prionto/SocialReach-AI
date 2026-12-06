"""Audience segmentation, eligibility evaluation, and recipient compilation service."""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Set, Tuple

from django.db import transaction
from django.utils import timezone

from apps.campaigns.models import (
    Campaign, CampaignRecipient, AudienceSegment, CampaignSuppressionRecord
)
from apps.contacts.models import Contact
from apps.crm.models import Customer, Lead
from apps.unified_inbox.models import Conversation

logger = logging.getLogger(__name__)


class CampaignAudienceService:
    """Service to evaluate, filter, and compile campaign recipient queues."""

    @classmethod
    def preview_audience(cls, business, channel_type: str, criteria: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculates eligible and excluded recipient counts for a given audience filter criteria
        without writing records to the database.
        """
        targets = cls._resolve_target_contacts(business, criteria)
        suppressed_destinations = cls._get_suppressed_destinations(business, channel_type)

        eligible_count = 0
        excluded_count = 0
        exclusion_breakdown = {
            'NO_DESTINATION': 0,
            'SUPPRESSED': 0,
            'DUPLICATE': 0,
        }

        seen_destinations: Set[str] = set()

        for item in targets:
            destination = cls._extract_destination(item, channel_type)
            if not destination:
                excluded_count += 1
                exclusion_breakdown['NO_DESTINATION'] += 1
                continue

            if destination in seen_destinations:
                excluded_count += 1
                exclusion_breakdown['DUPLICATE'] += 1
                continue
            seen_destinations.add(destination)

            if destination in suppressed_destinations:
                excluded_count += 1
                exclusion_breakdown['SUPPRESSED'] += 1
                continue

            eligible_count += 1

        return {
            'total_targets': len(targets),
            'eligible_count': eligible_count,
            'excluded_count': excluded_count,
            'exclusion_breakdown': exclusion_breakdown,
        }

    @classmethod
    @transaction.atomic
    def compile_campaign_recipients(cls, campaign: Campaign) -> Tuple[int, int]:
        """
        Builds the persistent CampaignRecipient delivery queue for the campaign.
        Deduplicates destinations and records exclusion reasons for non-eligible targets.
        Returns (eligible_count, excluded_count).
        """
        business = campaign.business
        channel_type = campaign.channel_type
        criteria = campaign.audience_criteria or {}

        # If a saved segment was selected, incorporate its filter_conditions
        if campaign.audience_segment and campaign.audience_segment.filter_conditions:
            criteria = {**campaign.audience_segment.filter_conditions, **criteria}

        targets = cls._resolve_target_contacts(business, criteria)
        suppressed_destinations = cls._get_suppressed_destinations(business, channel_type)

        # Remove only PENDING/SKIPPED draft recipients if re-compiling; preserve SENT/DELIVERED/PROCESSING/FAILED
        campaign.recipients.filter(
            status__in=[CampaignRecipient.Status.PENDING, CampaignRecipient.Status.SKIPPED]
        ).delete()

        # Preserve any destinations already in active/completed states
        existing_locked_destinations: Set[str] = set(
            campaign.recipients.filter(channel_type=channel_type).values_list('destination', flat=True)
        )

        eligible_count = 0
        excluded_count = 0
        seen_destinations: Set[str] = set(existing_locked_destinations)
        recipients_to_create: List[CampaignRecipient] = []

        for idx, item in enumerate(targets):
            customer = item.get('customer')
            lead = item.get('lead')
            contact = item.get('contact')

            destination = cls._extract_destination(item, channel_type)

            if not destination:
                missing_key = (
                    f"MISSING:cust:{customer.id}" if customer else
                    f"MISSING:lead:{lead.id}" if lead else
                    f"MISSING:contact:{contact.id}" if contact else
                    f"MISSING:idx:{idx}"
                )
                if missing_key not in seen_destinations:
                    seen_destinations.add(missing_key)
                    recipients_to_create.append(
                        CampaignRecipient(
                            business=business,
                            campaign=campaign,
                            customer=customer,
                            lead=lead,
                            contact=contact,
                            channel_type=channel_type,
                            destination=missing_key,
                            status=CampaignRecipient.Status.SKIPPED,
                            exclusion_reason=CampaignRecipient.ExclusionReason.INVALID_DESTINATION,
                        )
                    )
                excluded_count += 1
                continue

            if destination in seen_destinations:
                continue  # Skip duplicate entries in queue creation
            seen_destinations.add(destination)

            # Check contact opt-out tag/status as well as suppression table
            contact_opted_out = False
            if contact:
                c_tags = [t.strip().upper() for t in (getattr(contact, 'tags', '') or '').split(',') if t.strip()]
                if getattr(contact, 'status', '') == 'OPT_OUT' or 'OPT_OUT' in c_tags or 'DND' in c_tags:
                    contact_opted_out = True

            if destination in suppressed_destinations or contact_opted_out:
                recipients_to_create.append(
                    CampaignRecipient(
                        business=business,
                        campaign=campaign,
                        customer=customer,
                        lead=lead,
                        contact=contact,
                        channel_type=channel_type,
                        destination=destination,
                        status=CampaignRecipient.Status.SKIPPED,
                        exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT,
                    )
                )
                excluded_count += 1
                continue

            # Render personalized preview content
            rendered = cls.render_personalized_content(campaign.message_body, item, business)

            recipients_to_create.append(
                CampaignRecipient(
                    business=business,
                    campaign=campaign,
                    customer=customer,
                    lead=lead,
                    contact=contact,
                    channel_type=channel_type,
                    destination=destination,
                    status=CampaignRecipient.Status.PENDING,
                    rendered_content=rendered,
                    idempotency_key=f"camp:{campaign.id}:ch:{channel_type}:dest:{destination}"[:120],
                )
            )
            eligible_count += 1

        # Bulk create recipients safely
        CampaignRecipient.objects.bulk_create(recipients_to_create, ignore_conflicts=True)

        total_persisted = campaign.recipients.count()
        eligible_persisted = campaign.recipients.filter(
            status__in=[
                CampaignRecipient.Status.PENDING,
                CampaignRecipient.Status.PROCESSING,
                CampaignRecipient.Status.SENT,
                CampaignRecipient.Status.DELIVERED,
                CampaignRecipient.Status.READ,
            ]
        ).count()
        excluded_persisted = campaign.recipients.filter(status=CampaignRecipient.Status.SKIPPED).count()

        campaign.total_recipients = total_persisted
        campaign.eligible_recipients = eligible_persisted
        campaign.excluded_recipients = excluded_persisted
        campaign.skipped_count = excluded_persisted
        campaign.save(update_fields=['total_recipients', 'eligible_recipients', 'excluded_recipients', 'skipped_count'])

        return eligible_count, excluded_count

    @classmethod
    def render_personalized_content(cls, template_text: str, target: Dict[str, Any], business) -> str:
        """Replaces dynamic variables in campaign template with recipient context."""
        if not template_text:
            return ""

        customer = target.get('customer')
        lead = target.get('lead')
        contact = target.get('contact')

        full_name = ''
        if customer:
            full_name = customer.full_name
        elif lead:
            full_name = lead.contact_name or lead.title
        elif contact:
            full_name = contact.full_name

        first_name = full_name.split()[0] if full_name else 'Valued Customer'
        company_name = getattr(customer, 'company_name', '') or getattr(lead, 'company_name', '') or ''
        email = getattr(customer, 'email', '') or getattr(lead, 'email', '') or getattr(contact, 'email', '') or ''
        phone = getattr(customer, 'phone_number', '') or getattr(lead, 'phone_number', '') or getattr(contact, 'phone_number', '') or ''

        replacements = {
            '{{first_name}}': first_name,
            '{{name}}': full_name or first_name,
            '{{customer_name}}': full_name or first_name,
            '{{business_name}}': business.name if business else 'SocialReach AI',
            '{{company}}': company_name,
            '{{email}}': email,
            '{{phone}}': phone,
        }

        content = template_text
        for key, val in replacements.items():
            content = content.replace(key, str(val))

        return content

    # -------------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------------

    @classmethod
    def _resolve_target_contacts(cls, business, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Resolves recipient objects based on audience criteria."""
        source_type = criteria.get('source_type', 'CUSTOMERS')
        results: List[Dict[str, Any]] = []

        if source_type in ('CUSTOMERS', 'ALL'):
            qs = Customer.objects.filter(business=business, status='ACTIVE').select_related('contact')
            categories = criteria.get('categories') or criteria.get('customer_categories')
            if categories:
                qs = qs.filter(category__in=categories)
            tags = criteria.get('tags')
            if tags:
                for t in tags:
                    qs = qs.filter(tags__icontains=t)

            for c in qs:
                results.append({'customer': c, 'contact': c.contact, 'lead': None})

        if source_type in ('LEADS', 'ALL'):
            qs = Lead.objects.filter(business=business, is_converted=False).select_related('contact', 'customer')
            stages = criteria.get('lead_stages')
            if stages:
                qs = qs.filter(stage_id__in=stages)
            lead_tags = criteria.get('lead_tags')
            if lead_tags:
                for t in lead_tags:
                    qs = qs.filter(tags__icontains=t)

            for l in qs:
                results.append({'lead': l, 'customer': l.customer, 'contact': l.contact})

        if source_type == 'CONTACTS':
            qs = Contact.objects.filter(business=business).select_related('crm_customer')
            for ct in qs:
                results.append({'contact': ct, 'customer': getattr(ct, 'crm_customer', None), 'lead': None})

        return results

    @classmethod
    def _extract_destination(cls, target: Dict[str, Any], channel_type: str) -> str:
        """Extracts and normalizes destination address (phone / PSID / IGSID) for the channel."""
        customer = target.get('customer')
        lead = target.get('lead')
        contact = target.get('contact')

        if channel_type == 'WHATSAPP':
            phone = ''
            if customer and customer.phone_number:
                phone = customer.phone_number
            elif lead and lead.phone_number:
                phone = lead.phone_number
            elif contact and contact.phone_number:
                phone = contact.phone_number

            # Normalize phone: remove non-digits except leading +
            cleaned = re.sub(r'[^\d+]', '', phone.strip())
            return cleaned if len(cleaned) >= 7 else ''

        elif channel_type in ('FACEBOOK', 'INSTAGRAM'):
            # For Messenger and Instagram, destination is the user's external platform ID (PSID / IGSID)
            # Checked from contact or existing conversations
            if contact:
                conv = Conversation.objects.filter(
                    contact=contact,
                    channel_type='FACEBOOK' if channel_type == 'FACEBOOK' else 'INSTAGRAM'
                ).first()
                if conv and conv.external_conversation_id:
                    return conv.external_conversation_id
            return ''

        return ''

    @classmethod
    def _get_suppressed_destinations(cls, business, channel_type: str) -> Set[str]:
        """Fetches active suppression destinations for the business and channel."""
        qs = CampaignSuppressionRecord.objects.filter(
            business=business,
            is_active=True,
        )
        if channel_type:
            qs = qs.filter(channel_type__in=[channel_type, 'ALL'])

        return set(qs.values_list('destination', flat=True))
