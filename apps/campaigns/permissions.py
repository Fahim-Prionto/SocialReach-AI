"""Role-based access control and tenant isolation permissions for campaigns."""
from __future__ import annotations

from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership


def get_user_role(request, business) -> str:
    """Returns the user's role in the specified business."""
    if not request.user.is_authenticated:
        return 'ANONYMOUS'
    if request.user.is_superuser:
        return 'SUPER_ADMIN'
    membership = BusinessMembership.objects.filter(business=business, user=request.user).first()
    return membership.role if membership else 'NONE'


def is_business_admin(request, business) -> bool:
    """Checks if the user is a Business Admin or Owner."""
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'SUPER_ADMIN') or getattr(business, 'owner_id', None) == request.user.id


def is_manager_or_admin(request, business) -> bool:
    """Checks if the user is at least Manager level."""
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'SUPER_ADMIN') or getattr(business, 'owner_id', None) == request.user.id


def can_view_campaigns(request, business) -> bool:
    """Any active business member can view campaigns and dashboards."""
    role = get_user_role(request, business)
    return role != 'NONE' and role != 'ANONYMOUS'


def can_create_campaigns(request, business) -> bool:
    """Admins, managers, and content managers can create campaigns."""
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SUPER_ADMIN')


def can_edit_campaigns(request, business, campaign=None) -> bool:
    """Only drafts or pending campaigns can be edited by authorized roles."""
    if campaign and not campaign.is_editable:
        return False
    return can_create_campaigns(request, business)


def can_approve_campaigns(request, business) -> bool:
    """Only Business Admins can approve campaigns when approval is required."""
    return is_business_admin(request, business)


def can_schedule_campaigns(request, business) -> bool:
    """Admins and Managers can schedule campaigns."""
    return is_manager_or_admin(request, business)


def can_cancel_campaigns(request, business, campaign=None) -> bool:
    """Admins and Managers can cancel active or scheduled campaigns."""
    if campaign and not campaign.can_cancel:
        return False
    return is_manager_or_admin(request, business)


def can_manage_templates(request, business) -> bool:
    """Admins, managers, and content managers can author templates."""
    return can_create_campaigns(request, business)


def can_manage_audiences(request, business) -> bool:
    """Admins and managers can create and edit audience segments."""
    return is_manager_or_admin(request, business)
