"""Role-based access control and tenant isolation permissions for Content Studio."""
from __future__ import annotations

from apps.businesses.models import BusinessMembership


def get_user_role(request, business) -> str:
    """Returns the user's role in the specified business."""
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


def is_business_admin(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'SUPER_ADMIN') or getattr(business, 'owner_id', None) == request.user.id


def is_manager_or_admin(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'SUPER_ADMIN') or getattr(business, 'owner_id', None) == request.user.id


def can_view_content_studio(request, business) -> bool:
    role = get_user_role(request, business)
    return role not in ('NONE', 'ANONYMOUS')


def can_create_content(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SALES_AGENT', 'CUSTOMER_SUPPORT', 'SUPER_ADMIN')


def can_edit_content(request, business, post=None) -> bool:
    if post and not post.is_editable:
        return False
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SALES_AGENT', 'SUPER_ADMIN')


def can_delete_draft(request, business, post=None) -> bool:
    if post and post.status not in ('DRAFT', 'CANCELLED', 'REJECTED', 'CHANGES_REQUESTED'):
        return False
    role = get_user_role(request, business)
    if post and post.created_by_id == request.user.id and role in ('CONTENT_MANAGER', 'SALES_AGENT', 'MANAGER', 'BUSINESS_ADMIN', 'OWNER'):
        return True
    return is_manager_or_admin(request, business)


def can_upload_media(request, business) -> bool:
    return can_create_content(request, business)


def can_manage_media_library(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SUPER_ADMIN')


def can_manage_templates(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SUPER_ADMIN')


def can_submit_for_approval(request, business) -> bool:
    return can_create_content(request, business)


def can_approve_content(request, business) -> bool:
    """Admins, Managers, and designated Content Managers (subject to separation-of-duties in service)."""
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SUPER_ADMIN')


def can_reject_content(request, business) -> bool:
    return can_approve_content(request, business)


def can_schedule_content(request, business) -> bool:
    role = get_user_role(request, business)
    return role in ('BUSINESS_ADMIN', 'OWNER', 'MANAGER', 'CONTENT_MANAGER', 'SUPER_ADMIN')


def can_publish_now(request, business) -> bool:
    return can_schedule_content(request, business)


def can_cancel_scheduled(request, business, post=None) -> bool:
    if post and not post.can_cancel:
        return False
    return can_schedule_content(request, business)


def can_view_analytics(request, business) -> bool:
    return can_view_content_studio(request, business)


def can_manage_social_accounts(request, business) -> bool:
    return is_business_admin(request, business)
