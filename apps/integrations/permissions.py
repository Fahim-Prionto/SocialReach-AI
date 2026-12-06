"""
Permission utilities for the Integrations module.

Ensures strict tenant isolation and role-based access control:
Only authorized business owners or business administrators/managers can
view, connect, re-verify, or disconnect third-party platform credentials.
Team members (support agents, sales agents, read-only) cannot manage credentials.
"""
from __future__ import annotations

import functools
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.http import HttpResponseForbidden
from django.template.loader import render_to_string

from apps.businesses.models import Business, BusinessMembership


def can_manage_integrations(user, business: Business) -> bool:
    """
    Check if *user* has permission to manage credentials and channel connections
    for *business*.
    """
    if not user or not user.is_authenticated or not business:
        return False

    # Super Admin has emergency system access
    if getattr(user, 'is_super_admin', False) or user.is_superuser:
        return True

    # Business Owner always has full control
    if business.owner_id == user.pk:
        return True

    # Check active business membership role
    membership = BusinessMembership.objects.filter(
        business=business,
        user=user,
        status=BusinessMembership.Status.ACTIVE,
    ).first()

    if not membership:
        return False

    # Only BUSINESS_ADMIN and MANAGER can manage platform credentials
    allowed_roles = [
        BusinessMembership.Role.BUSINESS_ADMIN,
        BusinessMembership.Role.MANAGER,
    ]
    return membership.role in allowed_roles


def integration_management_required(view_func):
    """
    Decorator that verifies the user has permission to manage integrations
    for request.current_business.
    """
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')

        business = getattr(request, 'current_business', None)
        if not business:
            return redirect('business_select')

        if not can_manage_integrations(request.user, business):
            try:
                content = render_to_string("errors/403.html", request=request)
                return HttpResponseForbidden(content)
            except Exception:
                return HttpResponseForbidden("<h1>403 Forbidden</h1><p>You do not have permission to manage integrations for this business.</p>")

        return view_func(request, *args, **kwargs)

    return wrapper
