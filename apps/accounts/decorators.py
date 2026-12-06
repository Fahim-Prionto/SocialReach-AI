import functools

from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.template.loader import render_to_string

from apps.accounts.middleware import get_current_business  # re-exported for convenience

__all__ = [
    "super_admin_required",
    "business_access_required",
    "team_member_access_required",
    "get_current_business",
]


def _render_403(request):
    """Return an HttpResponseForbidden with the 403 template if available."""
    try:
        content = render_to_string("errors/403.html", request=request)
        return HttpResponseForbidden(content)
    except Exception:
        return HttpResponseForbidden("<h1>403 Forbidden</h1><p>You do not have permission to access this page.</p>")


def super_admin_required(view_func):
    """Allow only SUPER_ADMIN users. Others get 403; unauthenticated users are redirected to login."""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not request.user.is_super_admin:
            return _render_403(request)
        return view_func(request, *args, **kwargs)

    return wrapper


def business_access_required(view_func):
    """Allow BUSINESS_ADMIN and TEAM_MEMBER roles. Others get 403."""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not (request.user.is_business_admin or request.user.is_team_member):
            return _render_403(request)
        return view_func(request, *args, **kwargs)

    return wrapper


def team_member_access_required(view_func):
    """Allow only TEAM_MEMBER role. Others get 403."""

    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not request.user.is_team_member:
            return _render_403(request)
        return view_func(request, *args, **kwargs)

    return wrapper
