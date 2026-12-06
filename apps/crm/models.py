"""
SocialReach AI — CRM Models (Step 9)
Complete CRM & Lead Management system models.
Reuses existing: Business, Contact, User, BusinessMembership, Notification, Conversation.
"""
from __future__ import annotations

import os
import hashlib
from decimal import Decimal

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


# ---------------------------------------------------------------------------
# File upload helpers
# ---------------------------------------------------------------------------

def customer_document_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    hashed = hashlib.sha256(
        f"{instance.customer.business_id}_{instance.customer_id}_{filename}_{timezone.now().timestamp()}".encode()
    ).hexdigest()[:20]
    return f"crm/documents/business_{instance.customer.business_id}/{hashed}{ext}"


def product_image_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"crm/products/business_{instance.business_id}/{instance.pk or 'new'}{ext}"


# ---------------------------------------------------------------------------
# CRM Settings
# ---------------------------------------------------------------------------

class CRMSettings(models.Model):
    """Per-business CRM configuration."""

    business = models.OneToOneField(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='crm_settings',
        verbose_name=_('business'),
    )
    crm_name = models.CharField(_('CRM name'), max_length=100, default='CRM')
    currency = models.CharField(_('currency'), max_length=10, default='BDT')
    currency_symbol = models.CharField(_('currency symbol'), max_length=5, default='৳')
    country = models.CharField(_('country'), max_length=100, default='Bangladesh')
    timezone = models.CharField(_('timezone'), max_length=50, default='Asia/Dhaka')
    invoice_prefix = models.CharField(_('invoice prefix'), max_length=10, default='INV')
    quotation_prefix = models.CharField(_('quotation prefix'), max_length=10, default='QUO')
    sale_prefix = models.CharField(_('sale prefix'), max_length=10, default='SAL')
    payment_prefix = models.CharField(_('payment prefix'), max_length=10, default='PAY')
    default_tax_rate = models.DecimalField(_('default tax rate (%)'), max_digits=5, decimal_places=2, default=Decimal('0.00'))
    default_payment_terms = models.CharField(_('default payment terms'), max_length=255, default='Payment due within 30 days.')
    commission_type = models.CharField(
        _('commission type'),
        max_length=20,
        choices=[('PERCENTAGE', _('Percentage')), ('FIXED', _('Fixed Amount'))],
        default='PERCENTAGE',
    )
    default_commission_rate = models.DecimalField(_('default commission rate'), max_digits=5, decimal_places=2, default=Decimal('5.00'))
    followup_reminder_hours = models.PositiveIntegerField(_('follow-up reminder (hours before)'), default=2)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('CRM settings')
        verbose_name_plural = _('CRM settings')

    def __str__(self):
        return f"CRM Settings — {self.business.name}"


# ---------------------------------------------------------------------------
# Lead Source (configurable per business)
# ---------------------------------------------------------------------------

class LeadSource(models.Model):
    """Configurable lead source catalog per business."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='lead_sources',
        verbose_name=_('business'),
    )
    name = models.CharField(_('name'), max_length=100)
    icon = models.CharField(_('icon class'), max_length=60, blank=True)
    is_active = models.BooleanField(_('active'), default=True)
    sort_order = models.PositiveIntegerField(_('sort order'), default=0)

    class Meta:
        verbose_name = _('lead source')
        verbose_name_plural = _('lead sources')
        ordering = ['sort_order', 'name']
        unique_together = [('business', 'name')]

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Pipeline Stage
# ---------------------------------------------------------------------------

class PipelineStage(models.Model):
    """Configurable pipeline stages per business."""

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='pipeline_stages',
        verbose_name=_('business'),
    )
    name = models.CharField(_('stage name'), max_length=100)
    color = models.CharField(_('color hex'), max_length=10, default='#6366f1')
    probability = models.DecimalField(
        _('probability (%)'), max_digits=5, decimal_places=2, default=Decimal('50.00')
    )
    sort_order = models.PositiveIntegerField(_('sort order'), default=0)
    is_won = models.BooleanField(_('is won stage'), default=False)
    is_lost = models.BooleanField(_('is lost stage'), default=False)
    is_active = models.BooleanField(_('active'), default=True)

    class Meta:
        verbose_name = _('pipeline stage')
        verbose_name_plural = _('pipeline stages')
        ordering = ['sort_order', 'name']
        unique_together = [('business', 'name')]

    def __str__(self):
        return f"{self.name} ({self.business.name})"


# ---------------------------------------------------------------------------
# Product & Service Catalog
# ---------------------------------------------------------------------------

class ProductService(models.Model):
    """Product or service catalog per business."""

    class Type(models.TextChoices):
        PRODUCT = 'PRODUCT', _('Product')
        SERVICE = 'SERVICE', _('Service')

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', _('Active')
        INACTIVE = 'INACTIVE', _('Inactive')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='products_services',
        verbose_name=_('business'),
    )
    name = models.CharField(_('name'), max_length=255)
    sku = models.CharField(_('SKU / Code'), max_length=100, blank=True)
    category = models.CharField(_('category'), max_length=100, blank=True)
    item_type = models.CharField(_('type'), max_length=20, choices=Type.choices, default=Type.SERVICE)
    description = models.TextField(_('description'), blank=True)
    unit_price = models.DecimalField(_('unit price'), max_digits=12, decimal_places=2, default=Decimal('0.00'))
    cost_price = models.DecimalField(_('cost price'), max_digits=12, decimal_places=2, default=Decimal('0.00'))
    tax_rate = models.DecimalField(_('tax rate (%)'), max_digits=5, decimal_places=2, default=Decimal('0.00'))
    image = models.ImageField(_('image'), upload_to=product_image_path, null=True, blank=True)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('product / service')
        verbose_name_plural = _('products / services')
        ordering = ['name']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'item_type']),
        ]

    def __str__(self):
        return f"{self.name} ({self.business.name})"


# ---------------------------------------------------------------------------
# Customer
# ---------------------------------------------------------------------------

class Customer(models.Model):
    """
    CRM Customer — links back to contacts.Contact when available.
    """

    class Category(models.TextChoices):
        INDIVIDUAL = 'INDIVIDUAL', _('Individual')
        BUSINESS = 'BUSINESS', _('Business')

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', _('Active')
        INACTIVE = 'INACTIVE', _('Inactive')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='crm_customers',
        verbose_name=_('business'),
    )
    contact = models.OneToOneField(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='crm_customer',
        verbose_name=_('linked contact'),
    )
    full_name = models.CharField(_('full name'), max_length=255)
    phone_number = models.CharField(_('phone number'), max_length=30, blank=True)
    alt_phone_number = models.CharField(_('alternative phone'), max_length=30, blank=True)
    email = models.EmailField(_('email'), blank=True)
    category = models.CharField(_('category'), max_length=20, choices=Category.choices, default=Category.INDIVIDUAL)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.ACTIVE)
    street_address = models.CharField(_('street address'), max_length=255, blank=True)
    city = models.CharField(_('city'), max_length=100, blank=True)
    district = models.CharField(_('district'), max_length=100, blank=True)
    postal_code = models.CharField(_('postal code'), max_length=20, blank=True)
    country = models.CharField(_('country'), max_length=100, blank=True, default='Bangladesh')
    company_name = models.CharField(_('company name'), max_length=255, blank=True)
    industry = models.CharField(_('industry'), max_length=100, blank=True)
    website = models.URLField(_('website'), blank=True)
    company_address = models.TextField(_('company address'), blank=True)
    designation = models.CharField(_('designation'), max_length=100, blank=True)
    source = models.ForeignKey(
        LeadSource,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='customers',
        verbose_name=_('customer source'),
    )
    tags = models.CharField(_('tags'), max_length=500, blank=True, help_text=_('Comma-separated tags'))
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='assigned_customers',
        verbose_name=_('assigned employee'),
    )
    description = models.TextField(_('description'), blank=True)
    internal_notes = models.TextField(_('internal notes'), blank=True)
    last_contact_date = models.DateField(_('last contact date'), null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='created_customers',
        verbose_name=_('created by'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('customer')
        verbose_name_plural = _('customers')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'category']),
            models.Index(fields=['business', 'email']),
            models.Index(fields=['business', 'phone_number']),
            models.Index(fields=['business', 'created_at']),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.business.name})"

    @property
    def name(self):
        return self.full_name

    @property
    def phone(self):
        return self.phone_number

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    @property
    def address(self):
        return self.street_address or self.company_address

    @property
    def total_sales(self):
        return self.total_sales_amount

    @property
    def total_sales_amount(self):
        return self.sales.filter(
            status__in=['COMPLETED', 'PROCESSING']
        ).aggregate(total=models.Sum('total_amount'))['total'] or Decimal('0.00')

    @property
    def outstanding_due(self):
        return self.invoices.exclude(
            status__in=['PAID', 'CANCELLED']
        ).aggregate(due=models.Sum('due_amount'))['due'] or Decimal('0.00')


class CustomerNote(models.Model):
    """Internal notes for a customer."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='notes')
    note = models.TextField(_('note'))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='customer_notes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Note for {self.customer.full_name}"

    @property
    def author(self):
        return self.created_by


class CustomerDocument(models.Model):
    """Secure documents attached to a customer."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='documents')
    name = models.CharField(_('document name'), max_length=255)
    file = models.FileField(_('file'), upload_to=customer_document_path)
    file_size = models.PositiveIntegerField(_('file size (bytes)'), default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='uploaded_customer_docs',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.customer.full_name})"

    @property
    def title(self):
        return self.name


# ---------------------------------------------------------------------------
# Lead
# ---------------------------------------------------------------------------

class Lead(models.Model):
    """Core CRM Lead model."""

    class Priority(models.TextChoices):
        LOW = 'LOW', _('Low')
        MEDIUM = 'MEDIUM', _('Medium')
        HIGH = 'HIGH', _('High')
        URGENT = 'URGENT', _('Urgent')

    business = models.ForeignKey(
        'businesses.Business',
        on_delete=models.CASCADE,
        related_name='leads',
        verbose_name=_('business'),
    )
    title = models.CharField(_('lead title'), max_length=255)
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('customer'),
    )
    contact = models.ForeignKey(
        'contacts.Contact',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('contact'),
    )
    conversation = models.ForeignKey(
        'unified_inbox.Conversation',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('inbox conversation'),
    )
    contact_name = models.CharField(_('contact name'), max_length=255, blank=True)
    phone_number = models.CharField(_('phone'), max_length=30, blank=True)
    email = models.EmailField(_('email'), blank=True)
    company_name = models.CharField(_('company name'), max_length=255, blank=True)
    source = models.ForeignKey(
        LeadSource,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('lead source'),
    )
    interested_product = models.ForeignKey(
        ProductService,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('interested product/service'),
    )
    stage = models.ForeignKey(
        PipelineStage,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='leads',
        verbose_name=_('pipeline stage'),
    )
    priority = models.CharField(_('priority'), max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    estimated_value = models.DecimalField(
        _('estimated deal value'), max_digits=14, decimal_places=2, default=Decimal('0.00')
    )
    probability = models.DecimalField(
        _('probability (%)'), max_digits=5, decimal_places=2, default=Decimal('50.00')
    )
    expected_closing_date = models.DateField(_('expected closing date'), null=True, blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='assigned_leads',
        verbose_name=_('assigned employee'),
    )
    description = models.TextField(_('description'), blank=True)
    internal_notes = models.TextField(_('internal notes'), blank=True)
    is_converted = models.BooleanField(_('converted'), default=False)
    converted_at = models.DateTimeField(_('converted at'), null=True, blank=True)
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='converted_leads',
        verbose_name=_('converted by'),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='created_leads',
        verbose_name=_('created by'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('lead')
        verbose_name_plural = _('leads')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'stage']),
            models.Index(fields=['business', 'priority']),
            models.Index(fields=['business', 'is_converted']),
            models.Index(fields=['business', 'assigned_to']),
            models.Index(fields=['business', 'created_at']),
        ]

    def __str__(self):
        return f"{self.title} ({self.business.name})"

    @property
    def name(self):
        return self.title or self.contact_name

    @property
    def phone(self):
        return self.phone_number

    @property
    def expected_close_date(self):
        return self.expected_closing_date

    @property
    def weighted_value(self):
        return (self.estimated_value * self.probability / Decimal('100')).quantize(Decimal('0.01'))


class LeadActivity(models.Model):
    """Activity log for a lead."""

    class ActivityType(models.TextChoices):
        NOTE = 'NOTE', _('Note')
        CALL = 'CALL', _('Phone Call')
        EMAIL = 'EMAIL', _('Email')
        MEETING = 'MEETING', _('Meeting')
        STAGE_CHANGE = 'STAGE_CHANGE', _('Stage Change')
        ASSIGNMENT = 'ASSIGNMENT', _('Assignment')
        CONVERSION = 'CONVERSION', _('Conversion')
        FOLLOW_UP = 'FOLLOW_UP', _('Follow-up')
        OTHER = 'OTHER', _('Other')

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name='activities')
    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='lead_activities')
    activity_type = models.CharField(_('type'), max_length=20, choices=ActivityType.choices, default=ActivityType.NOTE)
    subject = models.CharField(_('subject'), max_length=255, blank=True)
    description = models.TextField(_('description'), blank=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='lead_activities',
    )
    activity_date = models.DateTimeField(_('activity date'), default=timezone.now)
    next_followup_date = models.DateField(_('next follow-up date'), null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-activity_date']

    def __str__(self):
        return f"{self.get_activity_type_display()} on {self.lead.title}"


# ---------------------------------------------------------------------------
# CRM Activity (generic — for customers)
# ---------------------------------------------------------------------------

class CRMActivity(models.Model):
    """General activity record for a customer."""

    class ActivityType(models.TextChoices):
        NOTE = 'NOTE', _('Internal Note')
        CALL = 'CALL', _('Phone Call')
        EMAIL = 'EMAIL', _('Email')
        MEETING = 'MEETING', _('Meeting')
        FOLLOW_UP = 'FOLLOW_UP', _('Follow-up')
        SALE = 'SALE', _('Sale')
        PAYMENT = 'PAYMENT', _('Payment')
        STATUS_CHANGE = 'STATUS_CHANGE', _('Status Change')
        DOCUMENT = 'DOCUMENT', _('Document')
        OTHER = 'OTHER', _('Other')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='crm_activities')
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='activities', null=True, blank=True,
    )
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name='crm_activities', null=True, blank=True)
    activity_type = models.CharField(_('type'), max_length=20, choices=ActivityType.choices, default=ActivityType.NOTE)
    subject = models.CharField(_('subject'), max_length=255)
    description = models.TextField(_('description'), blank=True)
    activity_date = models.DateTimeField(_('date'), default=timezone.now)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='crm_activities',
    )
    next_followup_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-activity_date']

    def __str__(self):
        return f"{self.subject} ({self.business.name})"

    @property
    def title(self):
        return self.subject

    @property
    def user(self):
        return self.performed_by


# ---------------------------------------------------------------------------
# Follow-up
# ---------------------------------------------------------------------------

class FollowUp(models.Model):
    """Scheduled follow-up task."""

    class FollowUpType(models.TextChoices):
        CALL = 'CALL', _('Phone Call')
        EMAIL = 'EMAIL', _('Email')
        WHATSAPP = 'WHATSAPP', _('WhatsApp')
        MEETING = 'MEETING', _('Meeting')
        MESSAGE = 'MESSAGE', _('Message')
        TASK = 'TASK', _('Task')
        OTHER = 'OTHER', _('Other')

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        COMPLETED = 'COMPLETED', _('Completed')
        MISSED = 'MISSED', _('Missed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    class Priority(models.TextChoices):
        LOW = 'LOW', _('Low')
        MEDIUM = 'MEDIUM', _('Medium')
        HIGH = 'HIGH', _('High')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='followups')
    title = models.CharField(_('title'), max_length=255)
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='followups', null=True, blank=True,
    )
    lead = models.ForeignKey(
        Lead, on_delete=models.CASCADE, related_name='followups', null=True, blank=True,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='followups',
    )
    followup_type = models.CharField(_('type'), max_length=20, choices=FollowUpType.choices, default=FollowUpType.CALL)
    scheduled_date = models.DateField(_('scheduled date'))
    scheduled_time = models.TimeField(_('scheduled time'), null=True, blank=True)
    description = models.TextField(_('description'), blank=True)
    priority = models.CharField(_('priority'), max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.PENDING)
    completion_notes = models.TextField(_('completion notes'), blank=True)
    completed_at = models.DateTimeField(_('completed at'), null=True, blank=True)
    reminder_sent = models.BooleanField(_('reminder sent'), default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_followups',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('follow-up')
        verbose_name_plural = _('follow-ups')
        ordering = ['scheduled_date', 'scheduled_time']
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'scheduled_date']),
            models.Index(fields=['assigned_to', 'status']),
        ]

    def __str__(self):
        return f"{self.title} ({self.scheduled_date})"


# ---------------------------------------------------------------------------
# Sale
# ---------------------------------------------------------------------------

class Sale(models.Model):
    """A sales transaction."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        PROCESSING = 'PROCESSING', _('Processing')
        COMPLETED = 'COMPLETED', _('Completed')
        CANCELLED = 'CANCELLED', _('Cancelled')

    class PaymentMethod(models.TextChoices):
        CASH = 'CASH', _('Cash')
        BANK = 'BANK', _('Bank Transfer')
        BKASH = 'BKASH', _('bKash')
        NAGAD = 'NAGAD', _('Nagad')
        ROCKET = 'ROCKET', _('Rocket')
        CARD = 'CARD', _('Card')
        OTHER = 'OTHER', _('Other')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='sales')
    sale_number = models.CharField(_('sale number'), max_length=50, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='sales')
    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True, related_name='sales')
    sale_date = models.DateField(_('sale date'), default=timezone.now)
    salesperson = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sales',
    )
    subtotal = models.DecimalField(_('subtotal'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(_('discount'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(_('tax'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    total_amount = models.DecimalField(_('total amount'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    paid_amount = models.DecimalField(_('paid amount'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    due_amount = models.DecimalField(_('due amount'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    payment_method = models.CharField(_('payment method'), max_length=20, choices=PaymentMethod.choices, blank=True)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.PENDING)
    notes = models.TextField(_('notes'), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_sales',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('sale')
        verbose_name_plural = _('sales')
        ordering = ['-sale_date', '-created_at']
        unique_together = [('business', 'sale_number')]
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'sale_date']),
            models.Index(fields=['business', 'customer']),
            models.Index(fields=['business', 'salesperson']),
        ]

    def __init__(self, *args, **kwargs):
        if 'assigned_to' in kwargs:
            kwargs['salesperson'] = kwargs.pop('assigned_to')
        super().__init__(*args, **kwargs)

    @property
    def assigned_to(self):
        return self.salesperson

    @assigned_to.setter
    def assigned_to(self, value):
        self.salesperson = value

    def __str__(self):
        return f"{self.sale_number} — {self.customer.full_name}"

    def recalculate(self):
        """Recalculate totals from line items (server-side)."""
        items = self.items.all()
        self.subtotal = sum((i.line_total for i in items), Decimal('0.00'))
        self.total_amount = self.subtotal - self.discount_amount + self.tax_amount
        self.due_amount = max(Decimal('0.00'), self.total_amount - self.paid_amount)


class SaleItem(models.Model):
    """Line item in a sale."""

    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(
        ProductService, on_delete=models.SET_NULL, null=True, blank=True, related_name='sale_items'
    )
    name = models.CharField(_('item name'), max_length=255)
    quantity = models.DecimalField(_('quantity'), max_digits=10, decimal_places=2, default=Decimal('1.00'))
    unit_price = models.DecimalField(_('unit price'), max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_rate = models.DecimalField(_('discount (%)'), max_digits=5, decimal_places=2, default=Decimal('0.00'))
    tax_rate = models.DecimalField(_('tax (%)'), max_digits=5, decimal_places=2, default=Decimal('0.00'))
    line_total = models.DecimalField(_('line total'), max_digits=14, decimal_places=2, default=Decimal('0.00'))

    def __init__(self, *args, **kwargs):
        if 'description' in kwargs:
            kwargs['name'] = kwargs.pop('description')
        super().__init__(*args, **kwargs)

    @property
    def description(self):
        return self.name

    @description.setter
    def description(self, value):
        self.name = value

    def save(self, *args, **kwargs):
        discounted = self.unit_price * (1 - self.discount_rate / 100)
        self.line_total = (discounted * self.quantity).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} x {self.quantity}"


# ---------------------------------------------------------------------------
# Quotation
# ---------------------------------------------------------------------------

class Quotation(models.Model):
    """Sales quotation."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        SENT = 'SENT', _('Sent')
        ACCEPTED = 'ACCEPTED', _('Accepted')
        REJECTED = 'REJECTED', _('Rejected')
        EXPIRED = 'EXPIRED', _('Expired')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='quotations')
    quotation_number = models.CharField(_('quotation number'), max_length=50, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='quotations')
    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True, related_name='quotations')
    issue_date = models.DateField(_('issue date'), default=timezone.now)
    expiry_date = models.DateField(_('expiry date'), null=True, blank=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    terms = models.TextField(_('terms and conditions'), blank=True)
    notes = models.TextField(_('notes'), blank=True)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.DRAFT)
    converted_to_sale = models.ForeignKey(
        Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name='from_quotation'
    )
    customer_name_snapshot = models.CharField(max_length=255, blank=True)
    customer_email_snapshot = models.EmailField(blank=True)
    customer_phone_snapshot = models.CharField(max_length=30, blank=True)
    customer_address_snapshot = models.TextField(blank=True)
    business_name_snapshot = models.CharField(max_length=255, blank=True)
    business_address_snapshot = models.TextField(blank=True)
    business_phone_snapshot = models.CharField(max_length=30, blank=True)
    business_email_snapshot = models.EmailField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_quotations',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [('business', 'quotation_number')]
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'customer']),
        ]

    def __str__(self):
        return f"{self.quotation_number} — {self.customer.full_name}"

    def capture_snapshot(self):
        if self.customer:
            self.customer_name_snapshot = self.customer.full_name
            self.customer_email_snapshot = self.customer.email or ''
            self.customer_phone_snapshot = self.customer.phone_number or ''
            self.customer_address_snapshot = self.customer.street_address or ''
        if self.business:
            self.business_name_snapshot = self.business.name
            self.business_address_snapshot = getattr(self.business, 'address', '') or ''
            self.business_phone_snapshot = getattr(self.business, 'phone', '') or getattr(self.business, 'phone_number', '') or ''
            self.business_email_snapshot = getattr(self.business, 'notification_email', '') or getattr(self.business, 'email', '') or ''

    @property
    def converted_sale(self):
        return self.converted_to_sale

    def recalculate(self):
        items = self.items.all()
        self.subtotal = sum((i.line_total for i in items), Decimal('0.00'))
        self.total_amount = self.subtotal - self.discount_amount + self.tax_amount


class QuotationItem(models.Model):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(ProductService, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1.00'))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))

    def __init__(self, *args, **kwargs):
        if 'description' in kwargs:
            kwargs['name'] = kwargs.pop('description')
        super().__init__(*args, **kwargs)

    @property
    def description(self):
        return self.name

    @description.setter
    def description(self, value):
        self.name = value

    def save(self, *args, **kwargs):
        discounted = self.unit_price * (1 - self.discount_rate / 100)
        self.line_total = (discounted * self.quantity).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Invoice
# ---------------------------------------------------------------------------

class Invoice(models.Model):
    """Invoice linked to a sale."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', _('Draft')
        ISSUED = 'ISSUED', _('Issued')
        PARTIALLY_PAID = 'PARTIALLY_PAID', _('Partially Paid')
        PAID = 'PAID', _('Paid')
        OVERDUE = 'OVERDUE', _('Overdue')
        CANCELLED = 'CANCELLED', _('Cancelled / Void')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='invoices')
    invoice_number = models.CharField(_('invoice number'), max_length=50, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='invoices')
    sale = models.OneToOneField(Sale, on_delete=models.SET_NULL, null=True, blank=True, related_name='invoice')
    issue_date = models.DateField(_('issue date'), default=timezone.now)
    due_date = models.DateField(_('due date'), null=True, blank=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    due_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    terms = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.DRAFT)
    customer_name_snapshot = models.CharField(max_length=255, blank=True)
    customer_email_snapshot = models.EmailField(blank=True)
    customer_phone_snapshot = models.CharField(max_length=30, blank=True)
    customer_address_snapshot = models.TextField(blank=True)
    business_name_snapshot = models.CharField(max_length=255, blank=True)
    business_address_snapshot = models.TextField(blank=True)
    business_phone_snapshot = models.CharField(max_length=30, blank=True)
    business_email_snapshot = models.EmailField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_invoices',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [('business', 'invoice_number')]
        indexes = [
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'customer']),
            models.Index(fields=['business', 'due_date']),
        ]

    def __str__(self):
        return f"{self.invoice_number} — {self.customer.full_name}"

    def capture_snapshot(self):
        if self.customer:
            self.customer_name_snapshot = self.customer.full_name
            self.customer_email_snapshot = self.customer.email or ''
            self.customer_phone_snapshot = self.customer.phone_number or ''
            self.customer_address_snapshot = self.customer.street_address or ''
        if self.business:
            self.business_name_snapshot = self.business.name
            self.business_address_snapshot = getattr(self.business, 'address', '') or ''
            self.business_phone_snapshot = getattr(self.business, 'phone', '') or getattr(self.business, 'phone_number', '') or ''
            self.business_email_snapshot = getattr(self.business, 'notification_email', '') or getattr(self.business, 'email', '') or ''

    def update_status(self):
        """Automatically update status based on paid vs total."""
        if self.total_amount <= 0:
            return
        if self.paid_amount >= self.total_amount:
            self.status = self.Status.PAID
        elif self.paid_amount > 0:
            self.status = self.Status.PARTIALLY_PAID
        elif self.due_date and timezone.now().date() > self.due_date:
            self.status = self.Status.OVERDUE


class InvoiceItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(ProductService, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1.00'))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    line_total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))

    def __init__(self, *args, **kwargs):
        if 'description' in kwargs:
            kwargs['name'] = kwargs.pop('description')
        super().__init__(*args, **kwargs)

    @property
    def description(self):
        return self.name

    @description.setter
    def description(self, value):
        self.name = value

    def save(self, *args, **kwargs):
        discounted = self.unit_price * (1 - self.discount_rate / 100)
        self.line_total = (discounted * self.quantity).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Payment
# ---------------------------------------------------------------------------

class Payment(models.Model):
    """Payment record — immutable after confirmation."""

    class Method(models.TextChoices):
        CASH = 'CASH', _('Cash')
        BANK = 'BANK', _('Bank Transfer')
        BKASH = 'BKASH', _('bKash')
        NAGAD = 'NAGAD', _('Nagad')
        ROCKET = 'ROCKET', _('Rocket')
        CARD = 'CARD', _('Card')
        OTHER = 'OTHER', _('Other')

    class Status(models.TextChoices):
        CONFIRMED = 'CONFIRMED', _('Confirmed')
        PARTIALLY_REVERSED = 'PARTIALLY_REVERSED', _('Partially Reversed')
        REVERSED = 'REVERSED', _('Reversed')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='crm_payments')
    payment_number = models.CharField(_('payment number'), max_length=50, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='payments')
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name='payments', null=True, blank=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name='payments', null=True, blank=True)
    payment_date = models.DateField(_('payment date'), default=timezone.now)
    amount = models.DecimalField(_('amount'), max_digits=14, decimal_places=2)
    method = models.CharField(_('method'), max_length=20, choices=Method.choices, default=Method.CASH)
    transaction_reference = models.CharField(_('transaction reference'), max_length=255, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(_('status'), max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='recorded_payments',
    )
    reversal_reason = models.TextField(_('reversal reason'), blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reversed_payments',
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(_('idempotency key'), max_length=128, blank=True, db_index=True)

    class Meta:
        ordering = ['-payment_date', '-created_at']
        unique_together = [('business', 'payment_number')]
        indexes = [
            models.Index(fields=['business', 'payment_date']),
            models.Index(fields=['business', 'customer']),
            models.Index(fields=['business', 'status']),
            models.Index(fields=['business', 'idempotency_key']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_business_payment_idempotency',
            ),
        ]

    def __str__(self):
        return f"{self.payment_number} — {self.amount}"

    @property
    def payment_method(self):
        return self.method

    @payment_method.setter
    def payment_method(self, val):
        self.method = val

    @property
    def total_reversed(self):
        return self.reversals.aggregate(s=models.Sum('amount'))['s'] or Decimal('0.00')

    @property
    def remaining_reversible_amount(self):
        return max(Decimal('0.00'), self.amount - self.total_reversed)


# ---------------------------------------------------------------------------
# Payment Reversal Audit Trail
# ---------------------------------------------------------------------------

class PaymentReversal(models.Model):
    """Immutable audit record for a full or partial payment reversal."""

    business = models.ForeignKey(
        'businesses.Business', on_delete=models.CASCADE, related_name='crm_payment_reversals'
    )
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='reversals')
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name='payment_reversals', null=True, blank=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name='payment_reversals', null=True, blank=True)
    amount = models.DecimalField(_('reversal amount'), max_digits=14, decimal_places=2)
    reason = models.TextField(_('reversal reason'))
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='crm_payment_reversals',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['business', 'created_at']),
            models.Index(fields=['payment']),
            models.Index(fields=['sale']),
            models.Index(fields=['invoice']),
        ]

    def __str__(self):
        return f"Reversal {self.amount} for {self.payment.payment_number}"



# ---------------------------------------------------------------------------
# Sales Target
# ---------------------------------------------------------------------------

class SalesTarget(models.Model):
    """Sales target for an employee within a period."""

    class Period(models.TextChoices):
        MONTHLY = 'MONTHLY', _('Monthly')
        QUARTERLY = 'QUARTERLY', _('Quarterly')
        YEARLY = 'YEARLY', _('Yearly')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='sales_targets')
    employee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sales_targets'
    )
    period = models.CharField(_('period'), max_length=20, choices=Period.choices, default=Period.MONTHLY)
    year = models.PositiveIntegerField(_('year'))
    month = models.PositiveIntegerField(_('month'), null=True, blank=True, help_text=_('1-12 for monthly targets'))
    quarter = models.PositiveIntegerField(_('quarter'), null=True, blank=True, help_text=_('1-4 for quarterly targets'))
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    target_amount = models.DecimalField(_('target amount'), max_digits=14, decimal_places=2)
    achieved_amount = models.DecimalField(_('achieved amount'), max_digits=14, decimal_places=2, default=Decimal('0.00'))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_targets',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __init__(self, *args, **kwargs):
        if 'period_type' in kwargs:
            kwargs['period'] = kwargs.pop('period_type')
        super().__init__(*args, **kwargs)

    @property
    def period_type(self):
        return self.period

    @period_type.setter
    def period_type(self, value):
        self.period = value

    @property
    def remaining_amount(self):
        return max(Decimal('0.00'), self.target_amount - self.achieved_amount)

    @property
    def achievement_percentage(self):
        if self.target_amount <= Decimal('0.00'):
            return Decimal('0.00')
        return ((self.achieved_amount / self.target_amount) * 100).quantize(Decimal('0.01'))

    class Meta:
        ordering = ['-year', '-month']
        indexes = [
            models.Index(fields=['business', 'employee', 'year']),
        ]

    def __str__(self):
        return f"{self.employee} — {self.period} target {self.year}"


# ---------------------------------------------------------------------------
# Commission
# ---------------------------------------------------------------------------

class CommissionRule(models.Model):
    """Commission rule for an employee (or business-wide default)."""

    class CommissionType(models.TextChoices):
        PERCENTAGE = 'PERCENTAGE', _('Percentage of Sale')
        FIXED = 'FIXED', _('Fixed Amount per Sale')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='commission_rules')
    name = models.CharField(_('rule name'), max_length=255, blank=True)
    employee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='commission_rules',
        null=True, blank=True,
    )
    product = models.ForeignKey(
        ProductService, on_delete=models.CASCADE, related_name='commission_rules',
        null=True, blank=True,
    )
    commission_type = models.CharField(_('type'), max_length=20, choices=CommissionType.choices, default=CommissionType.PERCENTAGE)
    rate = models.DecimalField(_('rate'), max_digits=7, decimal_places=2, default=Decimal('5.00'))
    calculation_basis = models.CharField(max_length=50, blank=True, default='SALE_COMPLETED')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __init__(self, *args, **kwargs):
        if 'rule_type' in kwargs:
            kwargs['commission_type'] = kwargs.pop('rule_type')
        super().__init__(*args, **kwargs)

    @property
    def rule_type(self):
        return self.commission_type

    @rule_type.setter
    def rule_type(self, value):
        self.commission_type = value

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Commission rule — {self.name or self.business.name}"


class CommissionRecord(models.Model):
    """Immutable commission record per sale."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', _('Pending')
        APPROVED = 'APPROVED', _('Approved')
        PAID = 'PAID', _('Paid')
        REVERSED = 'REVERSED', _('Reversed')

    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE, related_name='commission_records')
    employee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='commissions'
    )
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name='commissions')
    commission_type_snapshot = models.CharField(max_length=20)
    rate_snapshot = models.DecimalField(max_digits=7, decimal_places=2)
    eligible_amount_snapshot = models.DecimalField(max_digits=14, decimal_places=2)
    commission_amount = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    calculation_date = models.DateField(default=timezone.now)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='approved_commissions',
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def rate(self):
        return self.rate_snapshot

    @property
    def eligible_amount(self):
        return self.eligible_amount_snapshot

    class Meta:
        ordering = ['-created_at']
        unique_together = [('employee', 'sale')]
        indexes = [
            models.Index(fields=['business', 'employee', 'status']),
        ]

    def __str__(self):
        return f"Commission {self.commission_amount} for {self.employee} on {self.sale}"


# ---------------------------------------------------------------------------
# CRM Number Sequence (atomic, concurrency-safe document number generation)
# ---------------------------------------------------------------------------

class CRMNumberSequence(models.Model):
    """Atomic sequence counter for financial document numbers per business."""

    business = models.ForeignKey(
        'businesses.Business', on_delete=models.CASCADE, related_name='crm_sequences'
    )
    prefix = models.CharField(max_length=20)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [('business', 'prefix')]

    @classmethod
    def next(cls, business, prefix: str) -> int:
        """Atomically increment and return next sequence number."""
        with transaction.atomic():
            obj, _ = cls.objects.select_for_update().get_or_create(
                business=business, prefix=prefix,
                defaults={'last_number': 0}
            )
            obj.last_number += 1
            obj.save(update_fields=['last_number'])
            return obj.last_number

