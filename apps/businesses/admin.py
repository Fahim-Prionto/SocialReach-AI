from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from .models import Business, BusinessMembership


class BusinessMembershipInline(admin.TabularInline):
    model = BusinessMembership
    extra = 0
    autocomplete_fields = ['user']
    fields = ('user', 'role', 'status', 'joined_at', 'created_at')
    readonly_fields = ('created_at',)


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'slug',
        'owner',
        'email',
        'status',
        'is_active',
        'created_at',
    )
    list_filter = ('status', 'is_active', 'created_at')
    search_fields = ('name', 'slug', 'email', 'owner__email', 'owner__first_name', 'owner__last_name')
    prepopulated_fields = {'slug': ('name',)}
    inlines = [BusinessMembershipInline]
    actions = ['approve_businesses', 'reject_businesses', 'suspend_businesses']
    readonly_fields = ('created_at', 'updated_at')

    @admin.action(description=_('Approve selected businesses'))
    def approve_businesses(self, request, queryset):
        updated = queryset.update(status=Business.Status.APPROVED, is_active=True)
        self.message_user(request, _(f'{updated} businesses were approved.'))

    @admin.action(description=_('Reject selected businesses'))
    def reject_businesses(self, request, queryset):
        updated = queryset.update(status=Business.Status.REJECTED)
        self.message_user(request, _(f'{updated} businesses were marked as rejected.'))

    @admin.action(description=_('Suspend selected businesses'))
    def suspend_businesses(self, request, queryset):
        updated = queryset.update(status=Business.Status.SUSPENDED, is_active=False)
        self.message_user(request, _(f'{updated} businesses were suspended.'))


@admin.register(BusinessMembership)
class BusinessMembershipAdmin(admin.ModelAdmin):
    list_display = ('business', 'user', 'role', 'status', 'joined_at', 'created_at')
    list_filter = ('role', 'status', 'created_at')
    search_fields = ('business__name', 'user__email', 'user__first_name', 'user__last_name')
    readonly_fields = ('created_at',)
