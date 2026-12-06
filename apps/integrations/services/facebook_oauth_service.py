"""
Facebook OAuth Service.

Handles authorization URL generation, state validation, authorization code exchange,
and managed Page enumeration via the official Meta Graph API.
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

FACEBOOK_OAUTH_URL = 'https://www.facebook.com/{version}/dialog/oauth'

# Documented Meta permissions for Facebook Page management & Messenger
FACEBOOK_REQUIRED_PERMISSIONS = [
    'pages_show_list',
    'pages_read_engagement',
    'pages_manage_metadata',
    'pages_messaging',
]

# Extended permissions required for Content Studio Page publishing & insights
FACEBOOK_PUBLISHING_PERMISSIONS = [
    'pages_show_list',
    'pages_read_engagement',
    'pages_manage_metadata',
    'pages_messaging',
    'pages_manage_posts',
]


class FacebookOAuthService:
    """Manages the Facebook Login and Page discovery lifecycle."""

    @staticmethod
    def get_redirect_uri(request) -> str:
        """Construct the absolute OAuth callback redirect URI."""
        configured = getattr(settings, 'META_OAUTH_REDIRECT_URI', '')
        if configured:
            return configured
        return request.build_absolute_uri(reverse('facebook_callback'))

    @classmethod
    def get_authorization_url(cls, request, business: Business, user, include_publishing: bool = False) -> str:
        """
        Generate a cryptographically secure OAuth authorization URL bound to
        the active user and business.
        When include_publishing=True, requests pages_manage_posts for Content Studio.
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        if not app_id:
            raise ValueError("META_APP_ID is not configured in settings.")

        scopes = FACEBOOK_PUBLISHING_PERMISSIONS if include_publishing else FACEBOOK_REQUIRED_PERMISSIONS

        # Create one-time secure state record in DB
        state_record = OAuthState.generate(
            business=business,
            user=user,
            provider=OAuthState.Provider.FACEBOOK,
            expires_in_minutes=15,
            metadata={'include_publishing': include_publishing, 'scopes': scopes},
        )

        api_version = getattr(settings, 'META_GRAPH_API_VERSION', 'v22.0')
        base_oauth_url = FACEBOOK_OAUTH_URL.format(version=api_version)

        params = {
            'client_id': app_id,
            'redirect_uri': cls.get_redirect_uri(request),
            'state': state_record.state_token,
            'scope': ','.join(scopes),
            'response_type': 'code',
        }
        if include_publishing:
            params['auth_type'] = 'rerequest'
        return f"{base_oauth_url}?{urlencode(params)}"

    @classmethod
    def validate_callback_state(cls, state_token: str, user, current_business: Optional[Business] = None) -> OAuthState:
        """
        Validates state token authenticity, expiration, and ownership.
        Consumes the state token on success (one-time use).
        """
        if not state_token:
            raise ValueError("Missing OAuth state token.")

        state = OAuthState.objects.filter(
            state_token=state_token,
            provider=OAuthState.Provider.FACEBOOK,
        ).select_related('business', 'user').first()

        if not state:
            raise ValueError("Invalid OAuth state token.")

        if not state.is_valid():
            raise ValueError("OAuth state token has expired or already been consumed.")

        # Verify state is bound to current user
        if state.user_id != user.pk:
            raise ValueError("OAuth state token does not match authenticated user.")

        # Verify business matches if provided
        if current_business and state.business_id != current_business.pk:
            raise ValueError("OAuth state token does not match active business workspace.")

        # Consume token immediately
        state.mark_used()
        return state

    @classmethod
    def exchange_code_for_token(cls, code: str, redirect_uri: str) -> dict[str, Any]:
        """
        Exchange authorization code for a short-lived user access token,
        then exchange for a long-lived user token.
        """
        app_id = getattr(settings, 'META_APP_ID', '')
        app_secret = getattr(settings, 'META_APP_SECRET', '')

        if not app_id or not app_secret:
            raise ValueError("META_APP_ID or META_APP_SECRET is not configured.")

        client = MetaBaseClient()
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
            raise ValueError("Failed to obtain access token from Meta.")

        # Exchange for long-lived user token (~60 days)
        try:
            long_lived_response = client.request(
                'GET',
                'oauth/access_token',
                params={
                    'grant_type': 'fb_exchange_token',
                    'client_id': app_id,
                    'client_secret': app_secret,
                    'fb_exchange_token': short_lived_token,
                },
            )
            return long_lived_response
        except MetaAPIError:
            # Fallback to short-lived token if exchange fails
            return token_response

    @classmethod
    def get_manageable_pages(cls, user_access_token: str) -> list[dict[str, Any]]:
        """
        Retrieve all Facebook Pages the authorized user manages with their
        respective Page Access Tokens and category/picture metadata.
        """
        client = MetaBaseClient(access_token=user_access_token)
        response = client.request(
            'GET',
            'me/accounts',
            params={
                'fields': 'id,name,access_token,category,picture{url},tasks,is_published',
                'limit': 100,
            },
        )
        pages = response.get('data', [])
        return pages
