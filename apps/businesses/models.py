from django.db import models
from django.conf import settings
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _


class Business(models.Model):
    """
    Tenant/Business model representing an organization in SocialReach AI.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        APPROVED = 'APPROVED', _('Approved')
        REJECTED = 'REJECTED', _('Rejected')
        SUSPENDED = 'SUSPENDED', _('Suspended')

    name = models.CharField(_('business name'), max_length=255)
    slug = models.SlugField(
        _('business slug'),
        max_length=255,
        unique=True,
        db_index=True,
        help_text=_('Unique URL-friendly identifier for the business.'),
    )
    logo = models.ImageField(
        _('business logo'),
        upload_to='business_logos/',
        null=True,
        blank=True,
    )
    email = models.EmailField(_('business email'), max_length=255)
    phone_number = models.CharField(_('phone number'), max_length=30, blank=True)
    website = models.URLField(_('website'), max_length=255, blank=True)
    address = models.TextField(_('address'), blank=True)
    description = models.TextField(_('description'), blank=True)
    timezone = models.CharField(_('timezone'), max_length=50, default='UTC')
    language = models.CharField(_('language'), max_length=10, default='en')
    notification_email = models.BooleanField(_('email notifications'), default=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='owned_businesses',
        verbose_name=_('owner'),
    )
    status = models.CharField(
        _('approval status'),
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    is_active = models.BooleanField(_('is active'), default=True, db_index=True)
    schema_name = models.CharField(
        _('database schema name'),
        max_length=63,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        help_text=_('Isolated PostgreSQL schema name provisioned when the business is approved.'),
    )
    schema_provisioned = models.BooleanField(_('schema provisioned'), default=False, db_index=True)
    schema_provisioned_at = models.DateTimeField(_('schema provisioned at'), null=True, blank=True)
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        verbose_name = _('business')
        verbose_name_plural = _('businesses')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['slug', 'status']),
            models.Index(fields=['owner', 'status']),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or 'business'
            slug = base_slug
            counter = 1
            while Business.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)

    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED and self.is_active

    def get_expected_schema_name(self) -> str:
        """Return this business's immutable, PostgreSQL-safe schema name."""
        if self.schema_name:
            return self.schema_name
        if not self.pk:
            raise ValueError("Business must be saved before generating a schema name.")
        return f"tenant_{self.pk}"


class BusinessMembership(models.Model):
    """
    Associates users with businesses under specific tenant roles.
    """

    class Role(models.TextChoices):
        BUSINESS_ADMIN = 'BUSINESS_ADMIN', _('Business Admin')
        MANAGER = 'MANAGER', _('Manager')
        CUSTOMER_SUPPORT = 'CUSTOMER_SUPPORT', _('Customer Support')
        SALES_AGENT = 'SALES_AGENT', _('Sales Agent')
        CONTENT_MANAGER = 'CONTENT_MANAGER', _('Content Manager')
        READ_ONLY = 'READ_ONLY', _('Read Only')

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', _('Active')
        INVITED = 'INVITED', _('Invited')
        SUSPENDED = 'SUSPENDED', _('Suspended')

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='memberships',
        verbose_name=_('business'),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='business_memberships',
        verbose_name=_('user'),
    )
    role = models.CharField(
        _('membership role'),
        max_length=30,
        choices=Role.choices,
        default=Role.BUSINESS_ADMIN,
        db_index=True,
    )
    status = models.CharField(
        _('membership status'),
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    invited_at = models.DateTimeField(_('invited at'), null=True, blank=True)
    joined_at = models.DateTimeField(_('joined at'), null=True, blank=True)
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)

    class Meta:
        verbose_name = _('business membership')
        verbose_name_plural = _('business memberships')
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'user'],
                name='unique_business_user_membership',
            )
        ]
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['user', 'status']),
        ]

    def __str__(self):
        return f"{self.user} - {self.business} ({self.get_role_display()})"
