"""
Instagram OAuth Service.

Supports official Meta Instagram Login authorization path for Instagram Professional accounts
(Business and Creator accounts) using documented scopes:
- instagram_business_basic
- instagram_business_manage_messages
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode
from typing import Any, Optional

from django.conf import settings
from django.urls import reverse

from apps.businesses.models import Business
from apps.integrations.models import OAuthState
from apps.integrations.services.meta_base_client import MetaAPIError, MetaBaseClient

logger = logging.getLogger(__name__)

INSTAGRAM_AUTHORIZE_URL = 'https://www.instagram.com/oauth/authorize'
INSTAGRAM_OAUTH_TOKEN_URL = 'https://api.instagram.com/oauth/access_token'
INSTAGRAM_GRAPH_BASE = 'https://graph.instagram.com'

# Documented official permissions for Instagram Professional messaging
INSTAGRAM_REQUIRED_PERMISSIONS = [
    'instagram_business_basic',
    'instagram_business_manage_messages',
]

# Extended permissions when authorizing publishing via Instagram Login path
INSTAGRAM_PUBLISHING_PERMISSIONS = [
    'instagram_business_basic',
    'instagram_business_manage_messages',
    'instagram_business_manage_comments',
    'instagram_business_content_publish',
]


class InstagramOAuthService:
    """Manages the Instagram Login and account discovery lifecycle."""

    @staticmethod
    def get_redirect_uri(request) -> str:
        """Construct the absolute OAuth callback redirect URI for Instagram."""
        configured = getattr(settings, 'META_INSTAGRAM_REDIRECT_URI', '')
        if configured:
            return configured
        return request.build_absolute_uri(reverse('instagram_callback'))

    @classmethod
    def get_authorization_url(cls, request, business: Business, user, include_publishing: bool = False) -> str:
        """
        Generate a cryptographically secure Instagram OAuth authorization URL.
        Bound to the current user and business with 15-minute expiration.
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        if not app_id:
            raise ValueError("META_APP_ID is not configured in settings.")

        scopes = INSTAGRAM_PUBLISHING_PERMISSIONS if include_publishing else INSTAGRAM_REQUIRED_PERMISSIONS
        state_record = OAuthState.generate(
            business=business,
            user=user,
            provider=OAuthState.Provider.INSTAGRAM,
            expires_in_minutes=15,
            metadata={'include_publishing': include_publishing, 'scopes': scopes},
        )

        params = {
            'client_id': app_id,
            'redirect_uri': cls.get_redirect_uri(request),
            'response_type': 'code',
            'scope': ','.join(scopes),
            'state': state_record.state_token,
            'enable_fb_login': '0',
            'force_authentication': '1',
        }
        return f"{INSTAGRAM_AUTHORIZE_URL}?{urlencode(params)}"

    @classmethod
    def validate_callback_state(cls, state_token: str, user, current_business: Optional[Business] = None) -> OAuthState:
        """
        Validates state token authenticity, expiration, and ownership for Instagram.
        Consumes the state token on success (one-time use).
        """
        if not state_token:
            raise ValueError("Missing OAuth state token.")

        state = OAuthState.objects.filter(
            state_token=state_token,
            provider=OAuthState.Provider.INSTAGRAM,
        ).select_related('business', 'user').first()

        if not state:
            raise ValueError("Invalid OAuth state token.")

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
        Exchanges the authorization code for an Instagram access token,
        then exchanges for a long-lived access token (~60 days).
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        app_secret = getattr(settings, 'META_APP_SECRET', '')

        if not app_id or not app_secret:
            raise ValueError("META_APP_ID or META_APP_SECRET is not configured.")

        client = MetaBaseClient()

        # Step 1: Exchange code for short-lived token via POST
        data = {
            'client_id': app_id,
            'client_secret': app_secret,
            'grant_type': 'authorization_code',
            'redirect_uri': redirect_uri,
            'code': code,
        }

        # Try Instagram endpoint first; if Graph API is used, handle gracefully
        try:
            token_response = client.request(
                'POST',
                INSTAGRAM_OAUTH_TOKEN_URL,
                data=data,
            )
        except MetaAPIError:
            # Fallback to standard Meta Graph API exchange
            token_response = client.request(
                'GET',
                'oauth/access_token',
                params={
                    'client_id': app_id,
                    'client_secret': app_secret,
                    'redirect_uri': redirect_uri,
                    'code': code,
                },
            )

        short_lived_token = token_response.get('access_token')
        if not short_lived_token:
            raise ValueError("Failed to obtain Instagram access token.")

        # Step 2: Exchange for long-lived access token
        try:
            long_lived_response = client.request(
                'GET',
                f"{INSTAGRAM_GRAPH_BASE}/access_token",
                params={
                    'grant_type': 'ig_exchange_token',
                    'client_secret': app_secret,
                    'access_token': short_lived_token,
                },
            )
            return long_lived_response
        except Exception:
            return token_response

    @classmethod
    def get_account_details(cls, access_token: str) -> dict[str, Any]:
        """
        Retrieves identity and profile details for the authenticated Instagram account.
        """
        client = MetaBaseClient(access_token=access_token)
        try:
            # Check Instagram graph endpoint using configured API version
            info = client.request(
                'GET',
                f"{INSTAGRAM_GRAPH_BASE}/{client.api_version}/me",
                params={'fields': 'id,username,account_type,profile_picture_url'},
            )
            return info
        except Exception:
            # Fallback to standard Graph API
            info = client.request(
                'GET',
                'me',
                params={'fields': 'id,username,name,profile_picture_url'},
            )
            return info
