from django.contrib import admin
from django.utils.html import format_html

from apps.integrations.models import ChannelConnection, OAuthState


@admin.register(ChannelConnection)
class ChannelConnectionAdmin(admin.ModelAdmin):
    list_display = [
        'display_name',
        'business',
        'channel_type',
        'external_account_id',
        'display_phone_number',
        'status_badge',
        'connected_at',
        'last_verified_at',
    ]
    list_filter = ['channel_type', 'status', 'business']
    search_fields = ['display_name', 'display_phone_number', 'external_phone_number_id', 'external_account_id']
    readonly_fields = [
        'connected_at',
        'last_verified_at',
        'created_at',
        'updated_at',
        'status',
        'metadata',
    ]
    # NEVER show encrypted credential fields
    exclude = ['access_token_encrypted', 'app_secret_encrypted']

    fieldsets = [
        ('Basic Information', {
            'fields': ['business', 'channel_type', 'display_name', 'status'],
        }),
        ('External Identifiers', {
            'fields': [
                'external_account_id',
                'external_business_account_id',
                'external_phone_number_id',
                'display_phone_number',
            ],
        }),
        ('Metadata & Timestamps', {
            'fields': ['metadata', 'connected_at', 'last_verified_at', 'created_at', 'updated_at'],
        }),
    ]

    def status_badge(self, obj):
        colors = {
            'CONNECTED': '#28a745',
            'PENDING': '#ffc107',
            'DISCONNECTED': '#6c757d',
            'ERROR': '#dc3545',
            'SUSPENDED': '#fd7e14',
        }
        color = colors.get(obj.status, '#6c757d')
        return format_html(
            '<span style="color: {}; font-weight: bold;">● {}</span>',
            color, obj.get_status_display(),
        )
    status_badge.short_description = 'Status'


@admin.register(OAuthState)
class OAuthStateAdmin(admin.ModelAdmin):
    list_display = ['state_token_short', 'business', 'user', 'provider', 'is_used', 'created_at', 'expires_at']
    list_filter = ['provider', 'is_used', 'business']
    search_fields = ['state_token', 'business__name', 'user__email']
    readonly_fields = ['state_token', 'business', 'user', 'provider', 'created_at', 'expires_at', 'metadata']

    def state_token_short(self, obj):
        return f"{obj.state_token[:12]}..."
    state_token_short.short_description = 'State Token'

