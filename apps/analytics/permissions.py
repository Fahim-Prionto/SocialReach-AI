"""Role-based access control and tenant isolation permissions for Analytics & BI."""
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


def can_view_analytics(request, business) -> bool:
    role = get_user_role(request, business)
    return role not in ('NONE', 'ANONYMOUS')


def can_view_all_team_performance(request, business) -> bool:
    """Only Business Admin, Owner, Manager, or Super Admin can view all employees' metrics."""
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'SUPER_ADMIN')


def can_manage_custom_reports(request, business) -> bool:
    role = get_user_role(request, business)
    return role in (
        'BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SALES_AGENT', 'SUPER_ADMIN'
    )


def can_export_analytics(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'SUPER_ADMIN')
