"""
Social Media Integration Center & Meta Integrations Views.

Provides:
- Integrations Center dashboard (/business/integrations/)
- Connected Accounts Management (/business/integrations/accounts/)
- Facebook OAuth start, callback, page selection, and connection management
- Instagram OAuth start, callback, account selection, and connection management
- WhatsApp connection management (preserved from Step 4)
- Unified Meta Webhook endpoint (/webhooks/meta/)
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.decorators import business_access_required
from apps.integrations.forms import FacebookManualConnectForm, WhatsAppConnectionForm
from apps.integrations.models import ChannelConnection, OAuthState
from apps.integrations.permissions import can_manage_integrations, integration_management_required
from apps.integrations.services.facebook_oauth_service import FacebookOAuthService
from apps.integrations.services.facebook_page_service import FacebookPageService
from apps.integrations.services.instagram_login_service import InstagramLoginService
from apps.integrations.services.instagram_oauth_service import InstagramOAuthService
from apps.integrations.services.instagram_service import InstagramService
from apps.integrations.services.meta_webhook_service import MetaWebhookService, validate_meta_signature
from apps.integrations.tasks import dispatch_meta_webhook_event
from apps.unified_inbox.models import WebhookEvent
from apps.whatsapp.services.connection_service import WhatsAppConnectionService

logger = logging.getLogger(__name__)


# ─── 1. INTEGRATIONS CENTER & ACCOUNTS MANAGEMENT ────────────────────────────

@login_required
@business_access_required
def integrations_center_view(request: HttpRequest) -> HttpResponse:
    """
    Main Social Media Integration Center (/business/integrations/).
    Displays platform cards for WhatsApp, Facebook Pages, Facebook Messenger,
    Instagram, and upcoming channels.
    """
    business = request.current_business
    user_can_manage = can_manage_integrations(request.user, business)

    connections = ChannelConnection.objects.filter(business=business)
    wa_connections = connections.filter(channel_type=ChannelConnection.ChannelType.WHATSAPP)
    fb_connections = connections.filter(channel_type=ChannelConnection.ChannelType.FACEBOOK)
    ig_connections = connections.filter(channel_type=ChannelConnection.ChannelType.INSTAGRAM)

    wa_connected_count = wa_connections.filter(status=ChannelConnection.Status.CONNECTED).count()
    fb_connected_count = fb_connections.filter(status=ChannelConnection.Status.CONNECTED).count()
    ig_connected_count = ig_connections.filter(status=ChannelConnection.Status.CONNECTED).count()

    last_wa = wa_connections.order_by('-last_verified_at').first()
    last_fb = fb_connections.order_by('-last_verified_at').first()
    last_ig = ig_connections.order_by('-last_verified_at').first()

    context = {
        'business': business,
        'user_can_manage': user_can_manage,
        'page_title': 'Social Media Integrations',
        'breadcrumb': [
            {'label': 'Dashboard', 'url': 'business_dashboard'},
            {'label': 'Integrations', 'url': None},
        ],
        'wa_count': wa_connected_count,
        'wa_total': wa_connections.count(),
        'wa_last_verified': last_wa.last_verified_at if last_wa else None,

        'fb_count': fb_connected_count,
        'fb_total': fb_connections.count(),
        'fb_last_verified': last_fb.last_verified_at if last_fb else None,

        'ig_count': ig_connected_count,
        'ig_total': ig_connections.count(),
        'ig_last_verified': last_ig.last_verified_at if last_ig else None,
    }
    return render(request, 'integrations/center.html', context)


@login_required
@business_access_required
def connected_accounts_list(request: HttpRequest) -> HttpResponse:
    """
    Unified Connected Accounts Management view (/business/integrations/accounts/).
    Shows all connected social accounts across WhatsApp, Facebook, and Instagram.
    """
    business = request.current_business
    user_can_manage = can_manage_integrations(request.user, business)

    platform_filter = request.GET.get('platform', '').upper()
    status_filter = request.GET.get('status', '').upper()

    qs = ChannelConnection.objects.filter(business=business).order_by('-created_at')

    if platform_filter in [c.value for c in ChannelConnection.ChannelType]:
        qs = qs.filter(channel_type=platform_filter)
    if status_filter in [s.value for s in ChannelConnection.Status]:
        qs = qs.filter(status=status_filter)

    return render(request, 'integrations/accounts_list.html', {
        'business': business,
        'user_can_manage': user_can_manage,
        'accounts': qs,
        'platform_filter': platform_filter,
        'status_filter': status_filter,
        'page_title': 'Connected Social Accounts',
        'breadcrumb': [
            {'label': 'Dashboard', 'url': 'business_dashboard'},
            {'label': 'Integrations', 'url': 'business_integrations'},
            {'label': 'Connected Accounts', 'url': None},
        ],
    })


# ─── 2. FACEBOOK OAUTH & PAGE MANAGEMENT ─────────────────────────────────────

@login_required
@business_access_required
@integration_management_required
def facebook_connect(request: HttpRequest) -> HttpResponse:
    """Initiates official Facebook OAuth Login flow."""
    business = request.current_business
    try:
        include_publishing = request.GET.get('publishing') in ('1', 'true', 'yes')
        auth_url = FacebookOAuthService.get_authorization_url(
            request=request,
            business=business,
            user=request.user,
            include_publishing=include_publishing,
        )
        return redirect(auth_url)
    except Exception as exc:
        logger.error("Facebook connect initialization error: %s", exc)
        messages.error(request, f"Could not initiate Facebook connection: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
@integration_management_required
@require_http_methods(["GET", "POST"])
def facebook_manual_connect(request: HttpRequest) -> HttpResponse:
    """
    Allows connecting a Facebook Page directly using a Page Access Token or
    System User token (works even while Meta Business Verification is in review).
    """
    business = request.current_business
    if request.method == 'POST':
        form = FacebookManualConnectForm(request.POST)
        if form.is_valid():
            try:
                conn = FacebookPageService.connect_page_from_token(
                    business=business,
                    raw_token=form.cleaned_data['page_access_token'],
                    page_id=form.cleaned_data.get('page_id', ''),
                    display_name=form.cleaned_data.get('display_name', ''),
                )
                sub_err = conn.metadata.get('last_subscription_error')
                if conn.status == ChannelConnection.Status.CONNECTED:
                    messages.success(
                        request,
                        f"Connected Facebook Page '{conn.display_name}' ({conn.external_account_id}) and subscribed webhooks.",
                    )
                else:
                    messages.warning(
                        request,
                        f"Saved Page '{conn.display_name}' ({conn.external_account_id}), but webhook subscription needs attention: {sub_err}",
                    )
                return redirect('connected_accounts')
            except Exception as exc:
                logger.warning("Manual Facebook Page connect failed for %s: %s", business.slug, exc)
                messages.error(request, f"Could not connect Facebook Page: {exc}")
    else:
        form = FacebookManualConnectForm()

    return render(request, 'integrations/facebook_manual_connect.html', {
        'business': business,
        'form': form,
        'page_title': 'Connect Facebook Page (Token)',
        'breadcrumb': [
            {'label': 'Dashboard', 'url': 'business_dashboard'},
            {'label': 'Integrations', 'url': 'business_integrations'},
            {'label': 'Connect Facebook Page via Token', 'url': None},
        ],
    })


@login_required
@business_access_required
def facebook_callback(request: HttpRequest) -> HttpResponse:
    """
    Handles Meta OAuth callback: validates secure state, exchanges code for token,
    and redirects user to the Facebook Page selection interface.
    """
    error = request.GET.get('error')
    error_reason = request.GET.get('error_reason')
    error_desc = request.GET.get('error_description')

    if error or error_reason:
        msg = error_desc or error_reason or error or "Authorization was cancelled by user."
        messages.warning(request, f"Facebook connection cancelled: {msg}")
        return redirect('business_integrations')

    code = request.GET.get('code')
    state_token = request.GET.get('state')

    if not code or not state_token:
        messages.error(request, "Invalid authorization response received from Facebook.")
        return redirect('business_integrations')

    try:
        oauth_state = FacebookOAuthService.validate_callback_state(
            state_token=state_token,
            user=request.user,
            current_business=request.current_business,
        )
    except ValueError as exc:
        messages.error(request, f"Security verification failed: {exc}")
        return redirect('business_integrations')

    try:
        redirect_uri = FacebookOAuthService.get_redirect_uri(request)
        token_data = FacebookOAuthService.exchange_code_for_token(code, redirect_uri)
        user_access_token = token_data.get('access_token', '')

        pages = FacebookOAuthService.get_manageable_pages(user_access_token)

        if not pages:
            messages.warning(
                request,
                "No Facebook Pages found for this account. Ensure your Facebook user has admin access to at least one published Page."
            )
            return redirect('business_integrations')

        request.session['fb_temp_user_token'] = user_access_token
        request.session['fb_temp_state_id'] = oauth_state.pk

        return redirect('facebook_page_select')

    except Exception as exc:
        logger.error("Facebook OAuth exchange error: %s", exc)
        messages.error(request, f"Failed to complete Facebook authorization: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
@integration_management_required
def facebook_page_select(request: HttpRequest) -> HttpResponse:
    """
    Page Selection Interface: lists all available Facebook Pages retrieved from OAuth,
    allowing the business admin to select one or multiple Pages to connect.
    """
    business = request.current_business
    user_access_token = request.session.get('fb_temp_user_token')

    if not user_access_token:
        messages.info(request, "Facebook authorization session expired. Please connect again.")
        return redirect('business_integrations')

    if request.method == 'POST':
        selected_page_ids = request.POST.getlist('selected_pages')
        if not selected_page_ids:
            messages.warning(request, "Please select at least one Facebook Page to connect.")
            return redirect('facebook_page_select')

        try:
            pages = FacebookOAuthService.get_manageable_pages(user_access_token)
            pages_by_id = {p['id']: p for p in pages}
            state_obj = OAuthState.objects.filter(pk=request.session.get('fb_temp_state_id')).first()
            granted_scopes = (state_obj.metadata or {}).get('scopes') if state_obj else None

            connected_count = 0
            for pid in selected_page_ids:
                page_data = pages_by_id.get(pid)
                if not page_data:
                    continue

                page_token = page_data.get('access_token', '')
                picture_url = page_data.get('picture', {}).get('data', {}).get('url', '')

                FacebookPageService.connect_page(
                    business=business,
                    page_id=page_data['id'],
                    page_name=page_data.get('name', f"Page {pid}"),
                    page_access_token=page_token,
                    category=page_data.get('category', ''),
                    picture_url=picture_url,
                    tasks=page_data.get('tasks', []),
                    scopes=granted_scopes,
                )
                connected_count += 1

            request.session.pop('fb_temp_user_token', None)
            request.session.pop('fb_temp_state_id', None)

            messages.success(
                request,
                f"Successfully connected {connected_count} Facebook Page(s) and enabled Messenger integration."
            )
            return redirect('connected_accounts')

        except Exception as exc:
            logger.error("Error connecting Facebook pages: %s", exc)
            messages.error(request, f"Error saving Facebook Page connection: {exc}")
            return redirect('facebook_page_select')

    try:
        pages = FacebookOAuthService.get_manageable_pages(user_access_token)
        existing_ids = set(
            ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
            ).values_list('external_account_id', flat=True)
        )

        for p in pages:
            p['is_already_connected'] = p['id'] in existing_ids

        return render(request, 'integrations/facebook_page_select.html', {
            'business': business,
            'pages': pages,
            'page_title': 'Select Facebook Pages',
            'breadcrumb': [
                {'label': 'Dashboard', 'url': 'business_dashboard'},
                {'label': 'Integrations', 'url': 'business_integrations'},
                {'label': 'Select Facebook Pages', 'url': None},
            ],
        })
    except Exception as exc:
        logger.error("Error retrieving Facebook pages for selection: %s", exc)
        messages.error(request, f"Could not retrieve Facebook Pages: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
@integration_management_required
@require_POST
def facebook_verify(request: HttpRequest, pk: int) -> HttpResponse:
    """Re-verifies an existing Facebook Page connection."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.FACEBOOK)
    result = FacebookPageService.verify_connection(conn)
    if result['success']:
        messages.success(request, f"Page '{conn.display_name}' verified successfully.")
    else:
        messages.error(request, f"Page verification failed: {result.get('error')}")
    return redirect('connected_accounts')


@login_required
@business_access_required
@integration_management_required
@require_POST
def facebook_disconnect(request: HttpRequest, pk: int) -> HttpResponse:
    """Disconnects a Facebook Page connection without deleting historical conversations."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.FACEBOOK)
    FacebookPageService.disconnect_page(conn)
    messages.success(request, f"Facebook Page '{conn.display_name}' has been disconnected.")
    return redirect('connected_accounts')


# ─── 3. INSTAGRAM OAUTH & ACCOUNT MANAGEMENT ─────────────────────────────────

@login_required
@business_access_required
@integration_management_required
def instagram_connect(request: HttpRequest) -> HttpResponse:
    """
    Initiates Instagram authorization.
    Accepts ?method=instagram_login for direct Instagram Login API,
    or ?method=facebook_login (default) for Instagram via Facebook Login.
    """
    method = request.GET.get('method', '').lower()
    if method == 'instagram_login':
        return redirect('instagram_login_connect')

    business = request.current_business
    try:
        include_publishing = request.GET.get('publishing') in ('1', 'true', 'yes')
        auth_url = InstagramOAuthService.get_authorization_url(
            request=request,
            business=business,
            user=request.user,
            include_publishing=include_publishing,
        )
        return redirect(auth_url)
    except Exception as exc:
        logger.error("Instagram connect initialization error: %s", exc)
        messages.error(request, f"Could not initiate Instagram connection: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
def instagram_callback(request: HttpRequest) -> HttpResponse:
    """Handles Instagram via Facebook Login OAuth code callback and state verification."""
    error = request.GET.get('error')
    error_reason = request.GET.get('error_reason')
    error_desc = request.GET.get('error_description')

    if error or error_reason:
        messages.warning(request, f"Instagram connection cancelled: {error_desc or error_reason or error}")
        return redirect('business_integrations')

    code = request.GET.get('code')
    state_token = request.GET.get('state')

    if not code or not state_token:
        messages.error(request, "Invalid authorization response received from Instagram.")
        return redirect('business_integrations')

    try:
        oauth_state = InstagramOAuthService.validate_callback_state(
            state_token=state_token,
            user=request.user,
            current_business=request.current_business,
        )
    except ValueError as exc:
        messages.error(request, f"Security verification failed: {exc}")
        return redirect('business_integrations')

    try:
        redirect_uri = InstagramOAuthService.get_redirect_uri(request)
        token_data = InstagramOAuthService.exchange_code_for_token(code, redirect_uri)
        access_token = token_data.get('access_token', '')

        ig_details = InstagramOAuthService.get_account_details(access_token)
        account_id = str(ig_details.get('id', ''))
        username = ig_details.get('username', '')

        if not account_id:
            messages.error(request, "Could not determine your Instagram Account ID.")
            return redirect('business_integrations')

        InstagramService.connect_account(
            business=request.current_business,
            account_id=account_id,
            username=username,
            access_token=access_token,
            account_type=ig_details.get('account_type', 'BUSINESS'),
            profile_picture_url=ig_details.get('profile_picture_url', ''),
            auth_method='FACEBOOK_LOGIN',
            api_host='https://graph.facebook.com',
        )
        messages.success(request, f"Instagram account @{username} connected successfully via Facebook Login!")
        return redirect('connected_accounts')

    except Exception as exc:
        logger.error("Instagram OAuth exchange error: %s", exc)
        messages.error(request, f"Failed to complete Instagram authorization: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
@integration_management_required
def instagram_login_connect(request: HttpRequest) -> HttpResponse:
    """Initiates direct Instagram API with Instagram Login OAuth flow."""
    business = request.current_business
    try:
        auth_url = InstagramLoginService.get_authorization_url(
            request=request,
            business=business,
            user=request.user,
        )
        return redirect(auth_url)
    except Exception as exc:
        logger.error("Instagram Login connect initialization error: %s", exc)
        messages.error(request, f"Could not initiate Instagram Login: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
def instagram_login_callback(request: HttpRequest) -> HttpResponse:
    """Handles direct Instagram Login OAuth code callback and state verification."""
    error = request.GET.get('error')
    error_reason = request.GET.get('error_reason')
    error_desc = request.GET.get('error_description')

    if error or error_reason:
        messages.warning(request, f"Instagram Login cancelled: {error_desc or error_reason or error}")
        return redirect('business_integrations')

    code = request.GET.get('code')
    state_token = request.GET.get('state')

    if not code or not state_token:
        messages.error(request, "Invalid authorization response received from Instagram Login.")
        return redirect('business_integrations')

    try:
        oauth_state = InstagramLoginService.validate_callback_state(
            state_token=state_token,
            user=request.user,
            current_business=request.current_business,
        )
    except ValueError as exc:
        messages.error(request, f"Security verification failed: {exc}")
        return redirect('business_integrations')

    try:
        redirect_uri = InstagramLoginService.get_redirect_uri(request)
        token_data = InstagramLoginService.exchange_code_for_token(code, redirect_uri)
        access_token = token_data.get('access_token', '')
        user_id = str(token_data.get('user_id', ''))

        ig_details = InstagramLoginService.get_account_details(access_token, user_id=user_id)
        account_id = str(ig_details.get('id', user_id))
        username = ig_details.get('username', '')

        if not account_id:
            messages.error(request, "Could not determine your Instagram Account ID.")
            return redirect('business_integrations')

        conn = InstagramLoginService.connect_account(
            business=request.current_business,
            account_id=account_id,
            username=username,
            access_token=access_token,
            account_type=ig_details.get('account_type', 'BUSINESS'),
            profile_picture_url=ig_details.get('profile_picture_url', ''),
        )
        expires_in = token_data.get('expires_in')
        if expires_in:
            from datetime import timedelta
            from django.utils import timezone as dj_tz
            meta = dict(conn.metadata or {})
            meta['token_expires_at'] = (dj_tz.now() + timedelta(seconds=int(expires_in))).isoformat()
            conn.metadata = meta
            conn.save(update_fields=['metadata'])
        messages.success(request, f"Instagram account @{username} connected successfully via Instagram Login!")
        return redirect('connected_accounts')

    except Exception as exc:
        logger.error("Instagram Login exchange error: %s", exc)
        messages.error(request, f"Failed to complete Instagram Login authorization: {exc}")
        return redirect('business_integrations')


@login_required
@business_access_required
@integration_management_required
@require_POST
def instagram_verify(request: HttpRequest, pk: int) -> HttpResponse:
    """Re-verifies an existing Instagram account connection."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.INSTAGRAM)
    if conn.is_instagram_login:
        result = InstagramLoginService.verify_connection(conn)
    else:
        result = InstagramService.verify_connection(conn)

    if result['success']:
        messages.success(request, f"Instagram account '{conn.display_name}' verified successfully.")
    else:
        messages.error(request, f"Instagram verification failed: {result.get('error')}")
    return redirect('connected_accounts')


@login_required
@business_access_required
@integration_management_required
@require_POST
def instagram_disconnect(request: HttpRequest, pk: int) -> HttpResponse:
    """Disconnects an Instagram connection without deleting messages."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.INSTAGRAM)
    InstagramService.disconnect_account(conn)
    messages.success(request, f"Instagram account '{conn.display_name}' has been disconnected.")
    return redirect('connected_accounts')


# ─── 4. WHATSAPP CONNECTION MANAGEMENT (PRESERVED) ───────────────────────────

@login_required
@business_access_required
def whatsapp_integration_list(request: HttpRequest) -> HttpResponse:
    """List all WhatsApp ChannelConnections for the current business."""
    business = request.current_business
    connections = ChannelConnection.objects.filter(
        business=business,
        channel_type=ChannelConnection.ChannelType.WHATSAPP,
    ).order_by('-created_at')

    return render(request, 'integrations/whatsapp_list.html', {
        'connections': connections,
        'page_title': 'WhatsApp Integration',
        'breadcrumb': [
            {'label': 'Dashboard', 'url': 'business_dashboard'},
            {'label': 'Integrations', 'url': 'business_integrations'},
            {'label': 'WhatsApp', 'url': None},
        ],
    })


@login_required
@business_access_required
@integration_management_required
def whatsapp_connect(request: HttpRequest) -> HttpResponse:
    """Add a new WhatsApp connection."""
    business = request.current_business

    if request.method == 'POST':
        form = WhatsAppConnectionForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            try:
                conn = WhatsAppConnectionService.create_connection(
                    business=business,
                    display_name=cd['display_name'],
                    phone_number_id=cd['phone_number_id'],
                    waba_id=cd['waba_id'],
                    display_phone_number=cd['display_phone_number'],
                    access_token=cd['access_token'],
                    app_secret=cd.get('app_secret', ''),
                )
                result = WhatsAppConnectionService.verify_connection(conn)
                if result['success']:
                    messages.success(request, f"WhatsApp connected successfully: {conn.display_phone_number}")
                else:
                    messages.warning(
                        request,
                        f"Connection saved but verification failed: {result.get('error')}. Check credentials and retry."
                    )
                return redirect('whatsapp_integration')
            except Exception as exc:
                logger.error("WhatsApp connect error: %s", exc)
                messages.error(request, f"Failed to create connection: {exc}")
    else:
        form = WhatsAppConnectionForm()

    return render(request, 'integrations/whatsapp_connect.html', {
        'form': form,
        'page_title': 'Connect WhatsApp',
        'breadcrumb': [
            {'label': 'Dashboard', 'url': 'business_dashboard'},
            {'label': 'Integrations', 'url': 'business_integrations'},
            {'label': 'WhatsApp', 'url': 'whatsapp_integration'},
            {'label': 'Connect', 'url': None},
        ],
    })


@login_required
@business_access_required
@integration_management_required
@require_POST
def whatsapp_verify(request: HttpRequest, pk: int) -> HttpResponse:
    """Re-verify an existing WhatsApp ChannelConnection."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.WHATSAPP)
    result = WhatsAppConnectionService.verify_connection(conn)
    if result['success']:
        messages.success(request, "WhatsApp connection verified successfully.")
    else:
        messages.error(request, f"Verification failed: {result.get('error')}")
    return redirect('whatsapp_integration')


@login_required
@business_access_required
@integration_management_required
@require_POST
def whatsapp_disconnect(request: HttpRequest, pk: int) -> HttpResponse:
    """Disconnect an existing WhatsApp ChannelConnection."""
    business = request.current_business
    conn = get_object_or_404(ChannelConnection, pk=pk, business=business, channel_type=ChannelConnection.ChannelType.WHATSAPP)
    WhatsAppConnectionService.disconnect(conn)
    messages.success(request, f"WhatsApp number '{conn.display_name}' has been disconnected.")
    return redirect('whatsapp_integration')


# ─── 5. UNIFIED META WEBHOOK ENDPOINT ────────────────────────────────────────

@csrf_exempt
@require_http_methods(['GET', 'POST'])
def meta_webhook(request: HttpRequest) -> HttpResponse:
    """
    Unified Meta Webhook endpoint (/webhooks/meta/).
    Receives events for Facebook Pages, Messenger, and Instagram.

    GET: Meta verification handshake with hub.challenge.
    POST: HMAC-SHA256 signature verification and durable event processing.
    """
    if request.method == 'GET':
        mode = request.GET.get('hub.mode', '')
        token = request.GET.get('hub.verify_token', '')
        challenge = request.GET.get('hub.challenge', '')

        expected_token = getattr(settings, 'META_WEBHOOK_VERIFY_TOKEN', '')
        if mode == 'subscribe' and expected_token and token == expected_token:
            logger.info("Meta webhook challenge verified successfully.")
            return HttpResponse(challenge, content_type='text/plain', status=200)

        logger.warning("Meta webhook verification failed: invalid token or mode.")
        return HttpResponse('Forbidden', status=403)

    # POST: Inbound webhook event
    raw_body = request.body
    signature = request.headers.get('X-Hub-Signature-256', '')

    app_secret = getattr(settings, 'META_APP_SECRET', '')
    if app_secret and not validate_meta_signature(raw_body, signature, app_secret):
        logger.warning("Meta webhook signature validation failed.")
        return HttpResponse('Forbidden', status=403)

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, ValueError):
        return HttpResponse('Bad Request', status=400)

    dedup_key = hashlib.sha256(raw_body).hexdigest()
    event, created = WebhookEvent.objects.get_or_create(
        dedup_key=dedup_key,
        defaults={
            'provider': 'meta',
            'payload': payload,
            'processing_status': WebhookEvent.Status.RECEIVED,
        },
    )

    if not created:
        logger.debug("Duplicate Meta webhook event (dedup_key=%s) — ignored.", dedup_key[:16])
        return HttpResponse('OK', status=200)

    try:
        dispatch_meta_webhook_event(event.pk)
    except Exception as exc:
        logger.error("Meta webhook queue dispatch error: %s", exc)

    return HttpResponse('OK', status=200)
