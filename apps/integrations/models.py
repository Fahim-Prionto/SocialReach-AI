from __future__ import annotations

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.integrations.encryption import decrypt_credential, encrypt_credential


class ChannelConnection(models.Model):
    """
    Represents a single connected messaging channel for a business.
    One business may have multiple ChannelConnections (e.g. two WhatsApp numbers, multiple FB Pages).
    """

    class ChannelType(models.TextChoices):
        WHATSAPP = 'WHATSAPP', _('WhatsApp')
        FACEBOOK_MESSENGER = 'FACEBOOK', _('Facebook Messenger')
        INSTAGRAM = 'INSTAGRAM', _('Instagram DM')
        WEB_CHAT = 'WEB_CHAT', _('Web Chat')

    # Backward-compatible alias so ChannelType.FACEBOOK and ChannelType.FACEBOOK_MESSENGER both work
    ChannelType.FACEBOOK = ChannelType.FACEBOOK_MESSENGER

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        CONNECTED = 'CONNECTED', _('Connected')
        DISCONNECTED = 'DISCONNECTED', _('Disconnected')
        ERROR = 'ERROR', _('Error')
        SUSPENDED = 'SUSPENDED', _('Suspended')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='channel_connections',
        verbose_name=_('business'),
    )
    channel_type = models.CharField(
        _('channel type'),
        max_length=30,
        choices=ChannelType.choices,
        default=ChannelType.WHATSAPP,
        db_index=True,
    )
    display_name = models.CharField(
        _('display name'),
        max_length=255,
        help_text=_('Friendly label shown in the UI, e.g. "Main WhatsApp Number" or "Main FB Page"'),
    )
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    # ─── External / Meta identifiers ──────────────────────────────────────────
    external_account_id = models.CharField(
        _('External Account ID (WABA ID / FB Page ID / IG Account ID)'),
        max_length=255,
        blank=True,
        db_index=True,
    )
    external_business_account_id = models.CharField(
        _('Meta Business Account ID'),
        max_length=255,
        blank=True,
    )
    external_phone_number_id = models.CharField(
        _('Phone Number ID'),
        max_length=255,
        blank=True,
        db_index=True,
        help_text=_('Meta Phone Number ID — used to route inbound WhatsApp webhooks.'),
    )
    display_phone_number = models.CharField(
        _('display phone number'),
        max_length=30,
        blank=True,
        help_text=_('Human-readable phone number, e.g. +1 555 123 4567'),
    )

    # ─── Encrypted credentials (never stored in plain text) ───────────────────
    access_token_encrypted = models.TextField(
        _('access token (encrypted)'),
        blank=True,
        help_text=_('Fernet-encrypted access token. Set via set_access_token().'),
    )
    app_secret_encrypted = models.TextField(
        _('app secret (encrypted)'),
        blank=True,
        help_text=_('Fernet-encrypted app secret for HMAC webhook validation.'),
    )

    # ─── Flexible metadata ────────────────────────────────────────────────────
    metadata = models.JSONField(
        _('metadata'),
        default=dict,
        blank=True,
        help_text=_('Arbitrary extra data returned by Meta API (category, picture, profile, etc.).'),
    )

    # ─── Timestamps ───────────────────────────────────────────────────────────
    connected_at = models.DateTimeField(_('connected at'), null=True, blank=True)
    last_verified_at = models.DateTimeField(_('last verified at'), null=True, blank=True)
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        verbose_name = _('channel connection')
        verbose_name_plural = _('channel connections')
        ordering = ['-created_at']
        constraints = [
            # Ensure unique phone number ID per business
            models.UniqueConstraint(
                fields=['business', 'channel_type', 'external_phone_number_id'],
                condition=models.Q(external_phone_number_id__gt=''),
                name='unique_business_channel_phone',
            ),
            # Ensure unique external account ID (FB Page ID / IG Account ID) per business
            models.UniqueConstraint(
                fields=['business', 'channel_type', 'external_account_id'],
                condition=models.Q(external_account_id__gt=''),
                name='unique_business_channel_external_account',
            ),
        ]
        indexes = [
            models.Index(fields=['business', 'channel_type', 'status']),
            models.Index(fields=['channel_type', 'external_account_id']),
        ]

    def __str__(self) -> str:
        return f"{self.display_name} ({self.business.name} / {self.channel_type})"

    # ─── Credential helpers ───────────────────────────────────────────────────

    def get_access_token(self) -> str:
        return decrypt_credential(self.access_token_encrypted)

    def set_access_token(self, plaintext: str) -> None:
        self.access_token_encrypted = encrypt_credential(plaintext)

    def get_app_secret(self) -> str:
        return decrypt_credential(self.app_secret_encrypted)

    def set_app_secret(self, plaintext: str) -> None:
        self.app_secret_encrypted = encrypt_credential(plaintext)

    def mark_connected(self) -> None:
        self.status = self.Status.CONNECTED
        self.connected_at = timezone.now()
        self.last_verified_at = timezone.now()

    def mark_error(self) -> None:
        self.status = self.Status.ERROR

    def mark_disconnected(self) -> None:
        self.status = self.Status.DISCONNECTED

    @property
    def auth_method(self) -> str:
        """Returns authentication method ('INSTAGRAM_LOGIN', 'FACEBOOK_LOGIN', 'WHATSAPP_TOKEN', etc.)."""
        return self.metadata.get('auth_method', 'FACEBOOK_LOGIN' if self.channel_type == self.ChannelType.FACEBOOK else 'STANDARD')

    @property
    def api_host(self) -> str:
        """Returns base API host for this channel connection."""
        if self.auth_method == 'INSTAGRAM_LOGIN':
            return 'https://graph.instagram.com'
        return 'https://graph.facebook.com'

    @property
    def is_instagram_login(self) -> bool:
        """Returns True if this Instagram connection uses direct Instagram Login (User Token)."""
        return self.channel_type == self.ChannelType.INSTAGRAM and self.auth_method == 'INSTAGRAM_LOGIN'


class OAuthState(models.Model):
    """
    Cryptographically secure state tokens used in OAuth flows (Facebook, Instagram).
    Ensures CSRF protection and guarantees that callback maps directly to the authorized
    user and tenant business. One-time use with automatic expiration.
    """
    class Provider(models.TextChoices):
        FACEBOOK = 'FACEBOOK', _('Facebook')
        INSTAGRAM = 'INSTAGRAM', _('Instagram (Facebook Login)')
        INSTAGRAM_LOGIN = 'INSTAGRAM_LOGIN', _('Instagram Login')

    state_token = models.CharField(_('state token'), max_length=128, unique=True, db_index=True)
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='oauth_states',
        verbose_name=_('business'),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='oauth_states',
        verbose_name=_('user'),
    )
    provider = models.CharField(
        _('provider'),
        max_length=20,
        choices=Provider.choices,
        default=Provider.FACEBOOK,
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    expires_at = models.DateTimeField(_('expires at'))
    is_used = models.BooleanField(_('is used'), default=False)
    metadata = models.JSONField(_('metadata'), default=dict, blank=True)

    class Meta:
        verbose_name = _('OAuth state')
        verbose_name_plural = _('OAuth states')
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f"OAuthState({self.provider}, user={self.user_id}, biz={self.business_id})"

    def is_valid(self) -> bool:
        return not self.is_used and timezone.now() < self.expires_at

    def mark_used(self) -> None:
        self.is_used = True
        self.save(update_fields=['is_used'])

    @classmethod
    def generate(cls, business, user, provider='FACEBOOK', expires_in_minutes=15, metadata=None) -> OAuthState:
        """Generate a new secure, unguessable state token bound to business and user."""
        token = secrets.token_urlsafe(48)
        expires_at = timezone.now() + timedelta(minutes=expires_in_minutes)
        return cls.objects.create(
            state_token=token,
            business=business,
            user=user,
            provider=provider,
            expires_at=expires_at,
            metadata=metadata or {},
        )

