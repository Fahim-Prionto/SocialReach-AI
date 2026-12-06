"""
Centralized Meta messaging policy & dispatch-time eligibility validation layer
for WhatsApp Business Cloud API, Facebook Messenger, and Instagram Messaging.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.utils import timezone

from apps.campaigns.models import Campaign, CampaignRecipient, CampaignSettings
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

logger = logging.getLogger(__name__)

SUPPORTED_DISPATCH_CHANNELS = {'WHATSAPP', 'FACEBOOK', 'INSTAGRAM'}


@dataclass(frozen=True)
class PolicyValidationResult:
    eligible: bool
    code: str
    reason: str
    exclusion_reason: str = ''
    send_mode: str = 'TEXT'  # 'TEXT' or 'WHATSAPP_TEMPLATE'


class ChannelPolicyService:
    """
    Validates tenant, consent, connection, and official Meta channel policies
    both during preflight/scheduling and immediately prior to dispatch.
    """

    @classmethod
    def validate_campaign_channel(cls, campaign: Campaign) -> PolicyValidationResult:
        """Validates campaign-level business, connection, and channel rules."""
        business = campaign.business
        if not business or not business.is_active or business.status in ('REJECTED', 'SUSPENDED'):
            return PolicyValidationResult(
                eligible=False,
                code='BUSINESS_INACTIVE',
                reason="Business account is inactive or suspended.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CUSTOMER_INACTIVE,
            )

        if campaign.channel_type not in SUPPORTED_DISPATCH_CHANNELS:
            return PolicyValidationResult(
                eligible=False,
                code='CHANNEL_UNSUPPORTED',
                reason=f"Channel '{campaign.channel_type}' is not supported for direct campaign dispatch.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_UNSUPPORTED,
            )

        conn = campaign.channel_connection
        if not conn or conn.business_id != campaign.business_id:
            return PolicyValidationResult(
                eligible=False,
                code='CONNECTION_INACTIVE',
                reason="Campaign has no valid tenant-owned channel connection.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_DISCONNECTED,
            )

        if conn.channel_type != campaign.channel_type:
            return PolicyValidationResult(
                eligible=False,
                code='CHANNEL_UNSUPPORTED',
                reason="Campaign channel type does not match connected channel type.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_UNSUPPORTED,
            )

        if conn.status != ChannelConnection.Status.CONNECTED:
            return PolicyValidationResult(
                eligible=False,
                code='CONNECTION_INACTIVE',
                reason=f"Channel connection '{conn.display_name}' is not CONNECTED (status={conn.status}).",
                exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_DISCONNECTED,
            )

        return PolicyValidationResult(eligible=True, code='ELIGIBLE', reason='Campaign channel is valid.')

    @classmethod
    def validate_dispatch(
        cls,
        campaign: Campaign,
        recipient: CampaignRecipient,
        conversation: Optional[Conversation] = None,
        check_quota: bool = True,
    ) -> PolicyValidationResult:
        """
        Full dispatch-time validation for a specific recipient immediately prior to calling Meta APIs.
        Re-evaluates business status, connection status, suppression/opt-out, consent,
        customer status, channel messaging window / template policy, and quota.
        """
        from apps.campaigns.services.compliance_service import CampaignComplianceService

        # 1. Tenant ownership cross-check
        if recipient.business_id != campaign.business_id or recipient.campaign_id != campaign.id:
            return PolicyValidationResult(
                eligible=False,
                code='INELIGIBLE',
                reason="Recipient ownership mismatch with campaign tenant.",
                exclusion_reason=CampaignRecipient.ExclusionReason.NO_CONSENT,
            )

        # 2. Business & channel connection check
        camp_check = cls.validate_campaign_channel(campaign)
        if not camp_check.eligible:
            return camp_check

        # 3. Campaign active status check
        if campaign.status not in (Campaign.Status.SENDING, Campaign.Status.SCHEDULED):
            return PolicyValidationResult(
                eligible=False,
                code='INELIGIBLE',
                reason=f"Campaign is in non-dispatchable state '{campaign.status}'.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CAMPAIGN_CANCELLED,
            )

        # 4. Customer / Contact status & opt-out tags
        if recipient.customer and getattr(recipient.customer, 'status', 'ACTIVE') != 'ACTIVE':
            return PolicyValidationResult(
                eligible=False,
                code='INELIGIBLE',
                reason="Target customer record is not ACTIVE.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CUSTOMER_INACTIVE,
            )

        contact = recipient.contact or (recipient.customer.contact if recipient.customer else None) or (
            recipient.lead.contact if recipient.lead else None
        )
        if contact:
            if getattr(contact, 'status', '') == 'OPT_OUT':
                return PolicyValidationResult(
                    eligible=False,
                    code='SUPPRESSED',
                    reason="Contact status is OPT_OUT.",
                    exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT,
                )
            tags = [t.strip().upper() for t in (getattr(contact, 'tags', '') or '').split(',') if t.strip()]
            if 'OPT_OUT' in tags or 'DND' in tags or 'UNSUBSCRIBED' in tags:
                return PolicyValidationResult(
                    eligible=False,
                    code='SUPPRESSED',
                    reason="Contact carries OPT_OUT/DND tag.",
                    exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT,
                )

        # 5. Destination validity
        dest = (recipient.destination or '').strip()
        if not dest or dest.startswith('UNKNOWN') or dest.startswith('MISSING:'):
            return PolicyValidationResult(
                eligible=False,
                code='RECIPIENT_UNAVAILABLE',
                reason="Recipient has no valid destination address.",
                exclusion_reason=CampaignRecipient.ExclusionReason.INVALID_DESTINATION,
            )

        if campaign.channel_type == 'WHATSAPP':
            cleaned_phone = re.sub(r'[^\d+]', '', dest)
            if len(cleaned_phone) < 7:
                return PolicyValidationResult(
                    eligible=False,
                    code='RECIPIENT_UNAVAILABLE',
                    reason="Invalid WhatsApp phone destination.",
                    exclusion_reason=CampaignRecipient.ExclusionReason.INVALID_DESTINATION,
                )

        # 6. Suppression / Consent re-check
        if CampaignComplianceService.is_suppressed(campaign.business, dest, campaign.channel_type):
            return PolicyValidationResult(
                eligible=False,
                code='SUPPRESSED',
                reason="Destination is actively suppressed for marketing campaigns.",
                exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT,
            )

        # 7. Quota check
        if check_quota:
            settings_obj, _ = CampaignSettings.objects.get_or_create(business=campaign.business)
            if settings_obj.remaining_quota <= 0:
                return PolicyValidationResult(
                    eligible=False,
                    code='QUOTA_REACHED',
                    reason="Monthly campaign message quota exhausted.",
                    exclusion_reason=CampaignRecipient.ExclusionReason.QUOTA_EXCEEDED,
                )

        # 8. Resolve conversation if needed for window policy checks
        if conversation is None and contact is not None:
            conversation = Conversation.objects.filter(
                business=campaign.business,
                channel_connection=campaign.channel_connection,
                contact=contact,
            ).first()
        if conversation is None:
            conversation = Conversation.objects.filter(
                business=campaign.business,
                channel_connection=campaign.channel_connection,
                external_conversation_id=dest,
            ).first()

        # 9. Channel-specific Meta policy validation
        if campaign.channel_type == 'WHATSAPP':
            return cls._validate_whatsapp_policy(campaign, conversation)
        elif campaign.channel_type == 'FACEBOOK':
            return cls._validate_messenger_policy(conversation)
        elif campaign.channel_type == 'INSTAGRAM':
            return cls._validate_instagram_policy(campaign.channel_connection, conversation)

        return PolicyValidationResult(
            eligible=False,
            code='CHANNEL_UNSUPPORTED',
            reason=f"Unsupported channel '{campaign.channel_type}'.",
            exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_UNSUPPORTED,
        )

    @classmethod
    def _validate_whatsapp_policy(
        cls,
        campaign: Campaign,
        conversation: Optional[Conversation],
    ) -> PolicyValidationResult:
        template_name = (campaign.whatsapp_template_name or '').strip()
        if not template_name and campaign.template and campaign.template.is_whatsapp_official:
            template_name = (campaign.template.whatsapp_template_name or '').strip()

        # If a template object is attached explicitly claiming WA template, verify official flag
        if campaign.template and campaign.template.whatsapp_template_name and not campaign.template.is_whatsapp_official:
            if not template_name:
                return PolicyValidationResult(
                    eligible=False,
                    code='REQUIRES_APPROVED_TEMPLATE',
                    reason="Linked template is not marked as a Meta-approved official WhatsApp template.",
                    exclusion_reason=CampaignRecipient.ExclusionReason.TEMPLATE_REQUIRED,
                )

        if template_name:
            return PolicyValidationResult(
                eligible=True,
                code='ELIGIBLE',
                reason=f"Eligible via Meta-approved WhatsApp template '{template_name}'.",
                send_mode='WHATSAPP_TEMPLATE',
            )

        # No approved template specified: free-form WhatsApp text is ONLY permitted within active 24h session window
        if conversation:
            window_start = timezone.now() - timedelta(hours=24)
            has_recent_inbound = Message.objects.filter(
                conversation=conversation,
                direction=Message.Direction.INBOUND,
                created_at__gte=window_start,
            ).exists()
            if has_recent_inbound:
                return PolicyValidationResult(
                    eligible=True,
                    code='ELIGIBLE',
                    reason="Eligible within active 24-hour WhatsApp customer care window.",
                    send_mode='TEXT',
                )

        return PolicyValidationResult(
            eligible=False,
            code='REQUIRES_APPROVED_TEMPLATE',
            reason=(
                "WhatsApp Cloud API policy requires a Meta-approved template message to initiate or "
                "send marketing messages outside the 24-hour customer service window."
            ),
            exclusion_reason=CampaignRecipient.ExclusionReason.TEMPLATE_REQUIRED,
        )

    @classmethod
    def _validate_messenger_policy(cls, conversation: Optional[Conversation]) -> PolicyValidationResult:
        from apps.integrations.services.messenger_service import MessengerService

        if not conversation:
            return PolicyValidationResult(
                eligible=False,
                code='WINDOW_EXPIRED',
                reason="Facebook Messenger policy prohibits unsolicited outbound campaigns without an active customer conversation window.",
                exclusion_reason=CampaignRecipient.ExclusionReason.WINDOW_EXPIRED,
            )

        is_eligible, reason, _window_type, _expires = MessengerService.check_messaging_eligibility(conversation)
        if not is_eligible:
            return PolicyValidationResult(
                eligible=False,
                code='WINDOW_EXPIRED',
                reason=reason,
                exclusion_reason=CampaignRecipient.ExclusionReason.WINDOW_EXPIRED,
            )

        return PolicyValidationResult(
            eligible=True,
            code='ELIGIBLE',
            reason=reason,
            send_mode='TEXT',
        )

    @classmethod
    def _validate_instagram_policy(
        cls,
        conn: ChannelConnection,
        conversation: Optional[Conversation],
    ) -> PolicyValidationResult:
        from apps.integrations.services.instagram_service import InstagramService

        account_type = (conn.metadata or {}).get('account_type', 'BUSINESS')
        if account_type and str(account_type).upper() == 'PERSONAL':
            return PolicyValidationResult(
                eligible=False,
                code='CHANNEL_UNSUPPORTED',
                reason="Instagram Messaging API requires a Professional (Business or Creator) Instagram account.",
                exclusion_reason=CampaignRecipient.ExclusionReason.CHANNEL_UNSUPPORTED,
            )

        if not conversation:
            return PolicyValidationResult(
                eligible=False,
                code='WINDOW_EXPIRED',
                reason="Instagram Messaging policy prohibits unsolicited DMs without an active customer conversation window.",
                exclusion_reason=CampaignRecipient.ExclusionReason.WINDOW_EXPIRED,
            )

        is_eligible, reason, _window_type, _expires = InstagramService.check_messaging_eligibility(conversation)
        if not is_eligible:
            return PolicyValidationResult(
                eligible=False,
                code='WINDOW_EXPIRED',
                reason=reason,
                exclusion_reason=CampaignRecipient.ExclusionReason.WINDOW_EXPIRED,
            )

        return PolicyValidationResult(
            eligible=True,
            code='ELIGIBLE',
            reason=reason,
            send_mode='TEXT',
        )
