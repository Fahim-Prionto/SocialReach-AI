from django.db import models
from django.utils.translation import gettext_lazy as _


class Contact(models.Model):
    """
    Tenant-aware Contact model representing customers or leads of a business.
    """

    class Source(models.TextChoices):
        WHATSAPP = 'WHATSAPP', _('WhatsApp')
        FACEBOOK = 'FACEBOOK', _('Facebook')
        INSTAGRAM = 'INSTAGRAM', _('Instagram')
        WEBSITE = 'WEBSITE', _('Website')
        MANUAL = 'MANUAL', _('Manual')
        IMPORT = 'IMPORT', _('Import')

    class Status(models.TextChoices):
        NEW = 'NEW', _('New')
        LEAD = 'LEAD', _('Lead')
        CUSTOMER = 'CUSTOMER', _('Customer')
        INACTIVE = 'INACTIVE', _('Inactive')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='contacts',
        verbose_name=_('business'),
    )
    full_name = models.CharField(_('full name'), max_length=255)
    email = models.EmailField(_('email address'), blank=True)
    phone_number = models.CharField(_('phone number'), max_length=30, blank=True)
    profile_image = models.ImageField(
        _('profile image'),
        upload_to='contact_images/',
        null=True,
        blank=True,
    )
    source = models.CharField(
        _('source'),
        max_length=30,
        choices=Source.choices,
        default=Source.MANUAL,
        db_index=True,
    )
    status = models.CharField(
        _('status'),
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
        db_index=True,
    )
    notes = models.TextField(_('notes'), blank=True)
    tags = models.CharField(
        _('tags'),
        max_length=255,
        blank=True,
        help_text=_('Comma-separated list of tags (e.g. VIP, interested, retail)'),
    )
    created_at = models.DateTimeField(_('created at'), auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        verbose_name = _('contact')
        verbose_name_plural = _('contacts')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'source']),
            models.Index(fields=['business', 'email']),
            models.Index(fields=['business', 'created_at']),
        ]

    def __init__(self, *args, **kwargs):
        if 'name' in kwargs:
            kwargs['full_name'] = kwargs.pop('name')
        if 'phone' in kwargs:
            kwargs['phone_number'] = kwargs.pop('phone')
        super().__init__(*args, **kwargs)

    @property
    def name(self):
        return self.full_name

    @name.setter
    def name(self, val):
        self.full_name = val

    @property
    def phone(self):
        return self.phone_number

    @phone.setter
    def phone(self, val):
        self.phone_number = val

    def __str__(self):
        return f"{self.full_name} ({self.business.name})"
