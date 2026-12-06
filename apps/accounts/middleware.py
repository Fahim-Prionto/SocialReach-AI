from django.utils.deprecation import MiddlewareMixin


class TenantMiddleware(MiddlewareMixin):
    """
    Resolves the current Business tenant for authenticated non-super-admin users.
    Reads 'current_business_id' from the session and validates active membership.

    NOTE: Do NOT add this to settings.py MIDDLEWARE directly —
          the business-worker will handle that.
    """

    def process_request(self, request):
        # Lazy import to avoid circular imports at module load time
        from apps.businesses.models import BusinessMembership

        if not request.user.is_authenticated:
            request.current_business = None
            return

        # Super admins operate globally — no tenant context needed
        if request.user.is_super_admin:
            request.current_business = None
            return

        business_id = request.session.get("current_business_id")
        if business_id:
            try:
                membership = BusinessMembership.objects.select_related("business").get(
                    user=request.user,
                    business_id=business_id,
                    status=BusinessMembership.Status.ACTIVE
                    if hasattr(BusinessMembership, "Status")
                    else "ACTIVE",
                )
                request.current_business = membership.business
            except BusinessMembership.DoesNotExist:
                request.current_business = None
                request.session.pop("current_business_id", None)
        else:
            request.current_business = None

        # Requirement 8.8: If no business is selected but user has exactly one eligible active business, select it safely
        if request.current_business is None:
            eligible = BusinessMembership.objects.filter(
                user=request.user,
                status=BusinessMembership.Status.ACTIVE if hasattr(BusinessMembership, "Status") else "ACTIVE",
                business__is_active=True,
            ).select_related("business")
            if eligible.count() == 1:
                single_business = eligible.first().business
                request.current_business = single_business
                request.session["current_business_id"] = single_business.id


def get_current_business(request):
    """
    Convenience function: returns request.current_business or None.
    Safe to call even if TenantMiddleware hasn't set the attribute yet.
    """
    return getattr(request, "current_business", None)
