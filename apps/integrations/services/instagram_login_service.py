"""
Instagram Login Service (Instagram API with Instagram Login).

Implements official Meta authorization path for Instagram Professional accounts
(Business and Creator accounts) using direct Instagram Login credentials.

Key differences from Facebook Login path:
- Authorization endpoint: https://api.instagram.com/oauth/authorize
- Token exchange endpoint: https://api.instagram.com/oauth/access_token
- API host: https://graph.instagram.com
- User Access Token (not Page token)
- Permissions:
    - instagram_business_basic
    - instagram_business_manage_messages
    - instagram_business_manage_comments
    - instagram_business_content_publish
"""
from __future__ import annotations

import logging
from typing import Any, Optional
from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse

from apps.businesses.models import Business
from apps.integrations.models import ChannelConnection, OAuthState
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient
from apps.integrations.subscription_limits import check_channel_limit

logger = logging.getLogger(__name__)

INSTAGRAM_AUTHORIZE_URL = 'https://api.instagram.com/oauth/authorize'
INSTAGRAM_TOKEN_URL = 'https://api.instagram.com/oauth/access_token'
INSTAGRAM_GRAPH_BASE = 'https://graph.instagram.com'

# Documented current permissions for Instagram API with Instagram Login
INSTAGRAM_LOGIN_SCOPES = [
    'instagram_business_basic',
    'instagram_business_manage_messages',
    'instagram_business_manage_comments',
    'instagram_business_content_publish',
]


class InstagramLoginService:
    """Manages the Instagram API with Instagram Login authorization flow."""

    @staticmethod
    def get_redirect_uri(request) -> str:
        """Construct the absolute OAuth callback redirect URI for Instagram Login."""
        configured = getattr(settings, 'META_INSTAGRAM_LOGIN_REDIRECT_URI', '')
        if configured:
            return configured
        return request.build_absolute_uri(reverse('instagram_login_callback'))

    @classmethod
    def get_authorization_url(cls, request, business: Business, user) -> str:
        """
        Generate a cryptographically secure Instagram Login authorization URL.
        Bound to the current user and business with 15-minute expiration and single-use state.
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        if not app_id:
            raise ValueError("META_APP_ID is not configured in settings.")

        state_record = OAuthState.generate(
            business=business,
            user=user,
            provider=OAuthState.Provider.INSTAGRAM_LOGIN,
            expires_in_minutes=15,
        )

        params = {
            'client_id': app_id,
            'redirect_uri': cls.get_redirect_uri(request),
            'response_type': 'code',
            'scope': ','.join(INSTAGRAM_LOGIN_SCOPES),
            'state': state_record.state_token,
            'enable_fb_login': '0',
            'force_authentication': '1',
        }
        return f"{INSTAGRAM_AUTHORIZE_URL}?{urlencode(params)}"

    @classmethod
    def validate_callback_state(
        cls,
        state_token: str,
        user,
        current_business: Optional[Business] = None,
    ) -> OAuthState:
        """
        Validates state token authenticity, expiration, and ownership for Instagram Login.
        Consumes the state token on success (one-time use).
        """
        if not state_token:
            raise ValueError("Missing OAuth state token.")

        state = OAuthState.objects.filter(
            state_token=state_token,
            provider=OAuthState.Provider.INSTAGRAM_LOGIN,
        ).select_related('business', 'user').first()

        if not state:
            raise ValueError("Invalid OAuth state token for Instagram Login.")

        if not state.is_valid():
            raise ValueError("OAuth state token has expired or already been consumed.")

        if state.user_id != user.pk:
            raise ValueError("OAuth state token does not match authenticated user.")

        if current_business and state.business_id != current_business.pk:
            raise ValueError("OAuth state token does not match active business workspace.")

        state.mark_used()
        return state

    @classmethod
    def exchange_code_for_token(cls, code: str, redirect_uri: str) -> dict[str, Any]:
        """
        Exchanges the authorization code for a short-lived user token via api.instagram.com,
        then upgrades to a long-lived user token via graph.instagram.com (~60 days validity).
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        app_secret = getattr(settings, 'META_APP_SECRET', '')

        if not app_id or not app_secret:
            raise ValueError("META_APP_ID or META_APP_SECRET is not configured.")

        # Clean trailing Meta hash fragment if present
        cleaned_code = code.rstrip('#_')

        client = MetaBaseClient(base_host=INSTAGRAM_GRAPH_BASE)

        # Step 1: Exchange code for short-lived token via POST to api.instagram.com
        # Use direct absolute URL — token endpoint is NOT versioned
        data = {
            'client_id': app_id,
            'client_secret': app_secret,
            'grant_type': 'authorization_code',
            'redirect_uri': redirect_uri,
            'code': cleaned_code,
        }

        short_lived_resp = client.request(
            'POST',
            INSTAGRAM_TOKEN_URL,  # absolute URL — MetaBaseClient passes it through unchanged
            data=data,
        )

        short_lived_token = short_lived_resp.get('access_token')
        user_id = str(short_lived_resp.get('user_id', ''))

        if not short_lived_token:
            raise ValueError("Failed to obtain Instagram User access token from authorization code.")

        # Step 2: Upgrade to long-lived access token (~60 days) via graph.instagram.com
        # Endpoint: GET https://graph.instagram.com/access_token (NOT versioned)
        long_lived_url = f"{INSTAGRAM_GRAPH_BASE}/access_token"
        try:
            long_lived_resp = client.request(
                'GET',
                long_lived_url,  # absolute URL — MetaBaseClient passes it through unchanged
                params={
                    'grant_type': 'ig_exchange_token',
                    'client_secret': app_secret,
                    'access_token': short_lived_token,
                },
            )
            long_token = long_lived_resp.get('access_token', short_lived_token)
            expires_in = long_lived_resp.get('expires_in', 5184000)
        except Exception as exc:
            logger.warning("Could not upgrade to long-lived Instagram token; falling back to short-lived: %s", exc)
            long_token = short_lived_token
            expires_in = 3600

        return {
            'access_token': long_token,
            'user_id': user_id,
            'expires_in': expires_in,
            'token_type': 'user_token',
        }

    @classmethod
    def get_account_details(cls, access_token: str, user_id: str = '') -> dict[str, Any]:
        """
        Retrieves profile and professional account details using graph.instagram.com.
        """
        client = MetaBaseClient(access_token=access_token, base_host=INSTAGRAM_GRAPH_BASE)
        target = user_id if user_id else 'me'
        try:
            return client.request(
                'GET',
                target,
                params={'fields': 'id,username,account_type,profile_picture_url'},
            )
        except MetaAPIError as exc:
            logger.warning("Instagram details lookup for '%s' failed: %s; falling back to 'me'", target, exc)
            return client.request(
                'GET',
                'me',
                params={'fields': 'id,username,account_type,profile_picture_url'},
            )

    @classmethod
    def connect_account(
        cls,
        business: Business,
        account_id: str,
        username: str,
        access_token: str,
        account_type: str = 'BUSINESS',
        profile_picture_url: str = '',
    ) -> ChannelConnection:
        """
        Persists an Instagram Professional account authorized via Instagram Login.
        Stores encrypted User Access Token and distinct auth_method metadata.
        """
        can_add, limit_msg = check_channel_limit(business, ChannelConnection.ChannelType.INSTAGRAM)
        if not can_add:
            existing = ChannelConnection.objects.filter(
                business=business,
                channel_type=ChannelConnection.ChannelType.INSTAGRAM,
                external_account_id=account_id,
            ).first()
            if not existing:
                raise ValueError(limit_msg)

        display_name = f"@{username.lstrip('@')}" if username else f"Instagram {account_id}"
        metadata = {
            'username': username,
            'account_type': account_type,
            'profile_picture_url': profile_picture_url,
            'account_id': account_id,
            'auth_method': 'INSTAGRAM_LOGIN',
            'api_host': 'graph.instagram.com',
            'token_type': 'user_token',
            'scopes': INSTAGRAM_LOGIN_SCOPES,
        }

        conn, _ = ChannelConnection.objects.get_or_create(
            business=business,
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            external_account_id=account_id,
            defaults={
                'display_name': display_name,
                'status': ChannelConnection.Status.PENDING,
                'metadata': metadata,
            },
        )

        conn.display_name = display_name
        conn.set_access_token(access_token)
        conn.metadata.update(metadata)
        conn.mark_connected()
        conn.save()

        logger.info(
            "Connected Instagram account @%s (ID %s) for business '%s' via Instagram Login.",
            username, account_id, business.name,
        )
        return conn

    @staticmethod
    def verify_connection(conn: ChannelConnection) -> dict[str, Any]:
        """
        Verifies that the stored Instagram User Access Token remains valid on graph.instagram.com.
        """
        token = conn.get_access_token()
        if not token:
            conn.mark_error()
            conn.save(update_fields=['status'])
            return {'success': False, 'error': 'No access token stored.'}

        client = MetaBaseClient(access_token=token, base_host=INSTAGRAM_GRAPH_BASE)
        try:
            target = conn.external_account_id or 'me'
            info = client.request(
                'GET',
                target,
                params={'fields': 'id,username'},
            )
            conn.mark_connected()
            conn.metadata['verification_info'] = info
            conn.save(update_fields=['status', 'last_verified_at', 'metadata'])
            return {'success': True, 'info': info}
        except MetaAPIError as exc:
            conn.mark_error()
            conn.save(update_fields=['status'])
            return {'success': False, 'error': str(exc)}
