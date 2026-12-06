from django.contrib import admin
from .models import Contact


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'business', 'email', 'phone_number', 'source', 'status', 'created_at')
    list_filter = ('status', 'source', 'created_at', 'business')
    search_fields = ('full_name', 'email', 'phone_number', 'tags', 'business__name')
    readonly_fields = ('created_at', 'updated_at')
