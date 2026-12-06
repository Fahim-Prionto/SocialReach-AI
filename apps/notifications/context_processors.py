from apps.accounts.middleware import get_current_business
from apps.businesses.models import BusinessMembership
from .models import Notification


def notification_context(request):
    """
    Context processor to inject unread notification count, recent notifications,
    and the user's available businesses into all dashboard templates.
    """
    context = {
        'unread_notifications_count': 0,
        'recent_notifications': [],
        'user_businesses': [],
    }

    if not request.user.is_authenticated:
        return context

    # Get user's active businesses for top navbar switcher
    memberships = (
        BusinessMembership.objects.filter(
            user=request.user,
            status=BusinessMembership.Status.ACTIVE,
            business__is_active=True,
        )
        .select_related('business')
        .order_by('business__name')
    )
    context['user_businesses'] = [m.business for m in memberships]

    current_biz = get_current_business(request)
    if current_biz:
        notifications_qs = Notification.objects.filter(
            recipient=request.user,
            business=current_biz,
        )
        context['unread_notifications_count'] = notifications_qs.filter(is_read=False).count()
        context['recent_notifications'] = notifications_qs[:5]

    return context
