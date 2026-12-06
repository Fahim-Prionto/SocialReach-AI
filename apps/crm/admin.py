"""CRM Admin registration."""
from django.contrib import admin
from apps.crm.models import (
    CRMSettings, LeadSource, PipelineStage, ProductService,
    Customer, CustomerNote, CustomerDocument,
    Lead, LeadActivity, CRMActivity, FollowUp,
    Sale, SaleItem, Quotation, QuotationItem,
    Invoice, InvoiceItem, Payment,
    SalesTarget, CommissionRule, CommissionRecord,
)


@admin.register(CRMSettings)
class CRMSettingsAdmin(admin.ModelAdmin):
    list_display = ('business', 'currency', 'invoice_prefix', 'quotation_prefix', 'sale_prefix')
    search_fields = ('business__name',)


@admin.register(LeadSource)
class LeadSourceAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'is_active', 'sort_order')
    list_filter = ('is_active',)
    search_fields = ('name', 'business__name')


@admin.register(PipelineStage)
class PipelineStageAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'probability', 'sort_order', 'is_won', 'is_lost', 'is_active')
    list_filter = ('is_won', 'is_lost', 'is_active')
    search_fields = ('name', 'business__name')


@admin.register(ProductService)
class ProductServiceAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'item_type', 'unit_price', 'cost_price', 'status')
    list_filter = ('item_type', 'status')
    search_fields = ('name', 'sku', 'business__name')


class CustomerNoteInline(admin.TabularInline):
    model = CustomerNote
    extra = 0


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'business', 'category', 'status', 'email', 'phone_number', 'assigned_to', 'created_at')
    list_filter = ('category', 'status')
    search_fields = ('full_name', 'email', 'phone_number', 'company_name', 'business__name')
    inlines = [CustomerNoteInline]
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ('title', 'business', 'stage', 'priority', 'estimated_value', 'assigned_to', 'is_converted', 'created_at')
    list_filter = ('priority', 'is_converted')
    search_fields = ('title', 'contact_name', 'email', 'business__name')
    readonly_fields = ('created_at', 'updated_at', 'converted_at')


@admin.register(FollowUp)
class FollowUpAdmin(admin.ModelAdmin):
    list_display = ('title', 'business', 'followup_type', 'status', 'scheduled_date', 'assigned_to', 'priority')
    list_filter = ('status', 'followup_type', 'priority')
    search_fields = ('title', 'business__name')
    readonly_fields = ('created_at', 'updated_at')


class SaleItemInline(admin.TabularInline):
    model = SaleItem
    extra = 0


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = ('sale_number', 'business', 'customer', 'total_amount', 'paid_amount', 'due_amount', 'status', 'sale_date')
    list_filter = ('status', 'sale_date')
    search_fields = ('sale_number', 'customer__full_name', 'business__name')
    inlines = [SaleItemInline]
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    list_display = ('quotation_number', 'business', 'customer', 'total_amount', 'status', 'issue_date', 'expiry_date')
    list_filter = ('status',)
    search_fields = ('quotation_number', 'customer__full_name', 'business__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ('invoice_number', 'business', 'customer', 'total_amount', 'paid_amount', 'due_amount', 'status', 'due_date')
    list_filter = ('status',)
    search_fields = ('invoice_number', 'customer__full_name', 'business__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('payment_number', 'business', 'customer', 'amount', 'method', 'status', 'payment_date')
    list_filter = ('method', 'status')
    search_fields = ('payment_number', 'customer__full_name', 'business__name', 'transaction_reference')
    readonly_fields = ('created_at',)


@admin.register(SalesTarget)
class SalesTargetAdmin(admin.ModelAdmin):
    list_display = ('employee', 'business', 'period', 'year', 'month', 'target_amount')
    list_filter = ('period', 'year')
    search_fields = ('employee__email', 'business__name')


@admin.register(CommissionRecord)
class CommissionRecordAdmin(admin.ModelAdmin):
    list_display = ('employee', 'business', 'sale', 'commission_amount', 'status', 'calculation_date')
    list_filter = ('status',)
    search_fields = ('employee__email', 'business__name')
    readonly_fields = ('created_at',)
