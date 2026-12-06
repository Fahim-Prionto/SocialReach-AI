"""Super Admin Platform Configuration, Role Governance, and Support Access Models."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class PlatformSettings(models.Model):
    """Non-secret platform-wide operational configuration (secrets stay in env)."""

    platform_name = models.CharField(max_length=120, default='SocialReach AI')
    support_email = models.EmailField(blank=True, default='')
    allow_public_registration = models.BooleanField(default=True)
    require_business_approval = models.BooleanField(default=True)
    default_ai_provider = models.CharField(max_length=40, default='OPENAI')
    default_ai_model = models.CharField(max_length=80, default='gpt-4o-mini')
    maintenance_mode = models.BooleanField(default=False)
    maintenance_message = models.TextField(blank=True, default='Platform is undergoing scheduled maintenance.')

    # Public Website Landing & Subscription Showcase (managed from Super Admin)
    landing_hero_badge = models.CharField(max_length=120, default='AI-Powered Omnichannel SaaS')
    landing_hero_title = models.CharField(
        max_length=255,
        default='Engage Customers, Automate Sales & Scale Your Business with AI',
    )
    landing_hero_subtitle = models.TextField(
        default='Unified Inbox, WhatsApp, Messenger, Instagram, AI Assistant, CRM, Campaigns, Content Studio & Analytics in one multi-tenant platform.',
    )
    landing_cta_text = models.CharField(max_length=80, default='Get Started')
    landing_show_pricing = models.BooleanField(default=True)
    landing_announcement_banner = models.CharField(max_length=255, blank=True, default='')

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_platform_settings',
    )
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_solo(cls) -> 'PlatformSettings':
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class PlatformAdminRole(models.Model):
    """Granular platform administrator role assignment."""

    class Role(models.TextChoices):
        SUPER_ADMIN = 'SUPER_ADMIN', _('Super Admin')
        PLATFORM_ADMIN = 'PLATFORM_ADMIN', _('Platform Administrator')
        BILLING_ADMIN = 'BILLING_ADMIN', _('Billing Administrator')
        SUPPORT_ADMIN = 'SUPPORT_ADMIN', _('Support Administrator')
        READ_ONLY_AUDITOR = 'READ_ONLY_AUDITOR', _('Read-Only Auditor')

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='platform_admin_role',
    )
    role = models.CharField(max_length=30, choices=Role.choices, default=Role.READ_ONLY_AUDITOR)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_platform_roles',
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.user_id} -> {self.role}"


class SupportAccessSession(models.Model):
    """Audited, time-bounded, read-only-by-default Super Admin support access."""

    admin_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='support_access_sessions',
    )
    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='support_access_sessions',
    )
    reason = models.TextField()
    read_only = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True, db_index=True)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at']


class PlatformAIProvider(models.Model):
    """
    Super Admin-managed pool of AI API keys & models with token limits,
    live health status, and priority-ordered automatic failover for all businesses.
    """

    class ProviderType(models.TextChoices):
        OPENAI = 'OPENAI', _('OpenAI')
        GEMINI_COMPAT = 'GEMINI_COMPAT', _('Google Gemini (OpenAI-Compat)')
        GROQ = 'GROQ', _('Groq (OpenAI-Compat)')
        OPENROUTER = 'OPENROUTER', _('OpenRouter')
        CUSTOM = 'CUSTOM', _('Custom OpenAI-Compatible')

    class HealthStatus(models.TextChoices):
        UNCHECKED = 'UNCHECKED', _('Unchecked')
        HEALTHY = 'HEALTHY', _('Healthy')
        DEGRADED = 'DEGRADED', _('Degraded')
        QUOTA_EXCEEDED = 'QUOTA_EXCEEDED', _('Token Limit / Quota Exceeded')
        DOWN = 'DOWN', _('Down / Error')

    name = models.CharField(max_length=120)
    provider = models.CharField(max_length=30, choices=ProviderType.choices, default=ProviderType.OPENAI)
    model_name = models.CharField(max_length=120, default='gpt-4o-mini')
    base_url = models.URLField(blank=True, help_text=_('Optional OpenAI-compatible base URL.'))
    api_key_encrypted = models.TextField()
    priority = models.PositiveIntegerField(default=1, db_index=True, help_text=_('Lower number = higher priority.'))
    token_limit = models.BigIntegerField(null=True, blank=True, help_text=_('Blank = unlimited.'))
    tokens_used = models.BigIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    health_status = models.CharField(
        max_length=20,
        choices=HealthStatus.choices,
        default=HealthStatus.UNCHECKED,
        db_index=True,
    )
    last_health_check_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_platform_ai_providers',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['priority', 'id']

    def __str__(self) -> str:
        return f"{self.name} ({self.provider}:{self.model_name}, P{self.priority}, {self.health_status})"

    def set_api_key(self, raw_key: str) -> None:
        from apps.integrations.encryption import encrypt_credential
        self.api_key_encrypted = encrypt_credential((raw_key or '').strip())

    def get_api_key(self) -> str:
        from apps.integrations.encryption import decrypt_credential
        return decrypt_credential(self.api_key_encrypted) if self.api_key_encrypted else ''

    @property
    def masked_key(self) -> str:
        try:
            raw = self.get_api_key()
        except Exception:
            return '[ENCRYPTED]'
        if not raw:
            return '[EMPTY]'
        return f"{raw[:4]}...{raw[-4:]}" if len(raw) > 10 else '***'

    @property
    def remaining_tokens(self):
        if self.token_limit is None:
            return None
        return max(0, int(self.token_limit) - int(self.tokens_used))

    @property
    def has_quota_remaining(self) -> bool:
        return self.token_limit is None or self.tokens_used < self.token_limit
