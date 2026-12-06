"""
Subscription limit enforcement for channel integrations.

Checks SubscriptionEntitlementService first when the business has a
BusinessSubscription, falling back to DEFAULT_LIMITS if unassigned.
"""
from __future__ import annotations

from typing import Tuple
from apps.businesses.models import Business
from apps.integrations.models import ChannelConnection

DEFAULT_LIMITS = {
    'WHATSAPP': 3,
    'FACEBOOK': 5,
    'INSTAGRAM': 5,
}

FEATURE_KEY_BY_CHANNEL = {
    'WHATSAPP': 'whatsapp_connections',
    'FACEBOOK': 'facebook_connections',
    'INSTAGRAM': 'instagram_connections',
}


def check_channel_limit(business: Business, channel_type: str) -> Tuple[bool, str]:
    """
    Check if *business* can connect another account of *channel_type*.
    Returns (allowed: bool, reason: str).
    """
    if not business:
        return False, "No active business context."

    current_count = ChannelConnection.objects.filter(
        business=business,
        channel_type=channel_type,
        status=ChannelConnection.Status.CONNECTED,
    ).count()

    feature_key = FEATURE_KEY_BY_CHANNEL.get(channel_type)
    if feature_key:
        from apps.subscriptions.services.entitlement_service import SubscriptionEntitlementService
        sub = SubscriptionEntitlementService.get_subscription(business)
        if sub is not None:
            check = SubscriptionEntitlementService.check_entitlement(
                business, feature_key, current_count=current_count, requested_delta=1
            )
            if not check.allowed:
                return False, check.reason
            return True, ""

    max_allowed = DEFAULT_LIMITS.get(channel_type, 5)
    if current_count >= max_allowed:
        channel_label = dict(ChannelConnection.ChannelType.choices).get(channel_type, channel_type)
        return False, (
            f"Your current subscription plan allows a maximum of {max_allowed} "
            f"connected {channel_label} accounts (currently {current_count} connected). "
            f"Please upgrade your plan to connect more accounts."
        )

    return True, ""
