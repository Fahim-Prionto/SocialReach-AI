from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect

from apps.accounts.decorators import business_access_required
from apps.accounts.middleware import get_current_business
from apps.ai_assistant.models import BusinessAISettings
from apps.integrations.models import ChannelConnection


@login_required
@business_access_required
def inbox_view(request):
    """
    Unified Inbox — 3-column live interface.
    Column 1: Channel filter + conversation list (loaded via JS polling)
    Column 2: Message thread + send box (loaded via JS)
    Column 3: Contact profile panel
    """
    business = get_current_business(request)
    if not business:
        return redirect('business_select')

    # Real ChannelConnections for this business
    connections = ChannelConnection.objects.filter(
        business=business,
    ).order_by('channel_type', 'display_name')
    ai_settings = BusinessAISettings.get_for_business(business)

    context = {
        'business': business,
        'connections': connections,
        'ai_settings': ai_settings,
        'page_title': 'Unified Inbox',
    }
    return render(request, 'unified_inbox/inbox.html', context)
