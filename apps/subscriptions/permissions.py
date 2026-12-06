"""Role-based access control for Business Billing & Subscriptions."""
from __future__ import annotations

from apps.businesses.models import BusinessMembership


def get_user_role(request, business) -> str:
    if not request.user.is_authenticated:
        return 'ANONYMOUS'
    if request.user.is_superuser:
        return 'SUPER_ADMIN'
    membership = BusinessMembership.objects.filter(
        business=business,
        user=request.user,
        status=BusinessMembership.Status.ACTIVE,
    ).first()
    if membership:
        return membership.role
    if getattr(business, 'owner_id', None) == request.user.id:
        return 'OWNER'
    return 'NONE'


def can_view_billing(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'SUPER_ADMIN')


def can_manage_billing(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'SUPER_ADMIN')
