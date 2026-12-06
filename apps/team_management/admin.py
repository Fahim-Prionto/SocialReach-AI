from django.contrib import admin
from .models import TeamInvitation


@admin.register(TeamInvitation)
class TeamInvitationAdmin(admin.ModelAdmin):
    list_display = ('email', 'business', 'role', 'status', 'invited_by', 'expires_at', 'created_at')
    list_filter = ('status', 'role', 'business', 'created_at')
    search_fields = ('email', 'first_name', 'last_name', 'business__name')
    readonly_fields = ('token', 'created_at')
