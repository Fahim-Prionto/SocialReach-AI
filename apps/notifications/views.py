from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponseRedirect
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from .models import Notification


@login_required
@business_access_required
def notification_list_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    notifications = Notification.objects.filter(
        recipient=request.user,
        business=business,
    ).order_by('-created_at')

    filter_type = request.GET.get('type')
    if filter_type:
        notifications = notifications.filter(notification_type=filter_type)

    unread_only = request.GET.get('unread') == 'true'
    if unread_only:
        notifications = notifications.filter(is_read=False)

    return render(request, 'notifications/notification_list.html', {
        'business': business,
        'notifications': notifications,
        'filter_type': filter_type,
        'unread_only': unread_only,
    })


@login_required
@business_access_required
@require_POST
def notification_mark_read_view(request, pk):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    notification = get_object_or_404(
        Notification,
        pk=pk,
        recipient=request.user,
        business=business,
    )
    notification.is_read = True
    notification.save(update_fields=['is_read'])

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success', 'is_read': True})

    next_url = request.POST.get('next') or request.META.get('HTTP_REFERER') or 'notification_list'
    return HttpResponseRedirect(next_url)


@login_required
@business_access_required
@require_POST
def notification_mark_all_read_view(request):
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    Notification.objects.filter(
        recipient=request.user,
        business=business,
        is_read=False,
    ).update(is_read=True)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success'})

    messages.success(request, 'All notifications marked as read.')
    return redirect('notification_list')
