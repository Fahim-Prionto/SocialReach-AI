from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('apps.accounts.urls')),
    path('business/contacts/', include('apps.contacts.urls')),
    path('business/team/', include('apps.team_management.urls')),
    path('business/notifications/', include('apps.notifications.urls')),
    path('business/inbox/', include('apps.unified_inbox.urls')),
    path('business/subscription/', include('apps.subscriptions.urls')),
    path('business/integrations/', include('apps.integrations.urls')),
    path('business/ai/', include('apps.ai_assistant.urls')),
    path('business/knowledge-base/', include('apps.knowledge_base.urls')),
    path('business/automation/', include('apps.automation.urls')),
    path('business/crm/', include('apps.crm.urls')),
    path('business/campaigns/', include('apps.campaigns.urls')),
    path('business/content-studio/', include('apps.content_studio.urls')),
    path('business/analytics/', include('apps.analytics.urls')),
    path('business/', include('apps.businesses.urls')),
    path('superadmin/', include('apps.superadmin.urls')),
    path('team/', include('apps.team_management.urls')),
    path('webhooks/whatsapp/', include('apps.whatsapp.urls')),
    path('webhooks/meta/', include('apps.integrations.webhook_urls')),
]


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
else:
    urlpatterns += [
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
    ]
