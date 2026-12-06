from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext_lazy as _
from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """
    Admin configuration for the custom User model.
    Never exposes raw password hashes as editable fields.
    """
    model = User
    ordering = ('-date_joined',)
    list_display = (
        'email',
        'first_name',
        'last_name',
        'role',
        'is_email_verified',
        'is_staff',
        'is_active',
        'date_joined',
    )
    list_filter = (
        'role',
        'is_email_verified',
        'is_staff',
        'is_superuser',
        'is_active',
    )
    search_fields = ('email', 'first_name', 'last_name', 'phone_number')
    readonly_fields = ('date_joined', 'last_login')

    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        (_('Personal info'), {'fields': ('first_name', 'last_name', 'phone_number', 'profile_image')}),
        (
            _('Role & Verification'),
            {'fields': ('role', 'is_email_verified')},
        ),
        (
            _('Permissions'),
            {
                'fields': (
                    'is_active',
                    'is_staff',
                    'is_superuser',
                    'groups',
                    'user_permissions',
                ),
            },
        ),
        (_('Important dates'), {'fields': ('last_login', 'date_joined')}),
    )

    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': (
                    'email',
                    'password1',
                    'password2',
                    'first_name',
                    'last_name',
                    'role',
                    'is_staff',
                    'is_superuser',
                ),
            },
        ),
    )

    actions = ['activate_users', 'deactivate_users', 'mark_as_verified']

    @admin.action(description=_('Activate selected users'))
    def activate_users(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, _(f'{updated} users were successfully activated.'))

    @admin.action(description=_('Deactivate selected users'))
    def deactivate_users(self, request, queryset):
        # Prevent deactivating self
        targets = queryset.exclude(pk=request.user.pk)
        updated = targets.update(is_active=False)
        self.message_user(request, _(f'{updated} users were deactivated.'))

    @admin.action(description=_('Mark selected users as email verified'))
    def mark_as_verified(self, request, queryset):
        updated = queryset.update(is_email_verified=True)
        self.message_user(request, _(f'{updated} users were marked as verified.'))
