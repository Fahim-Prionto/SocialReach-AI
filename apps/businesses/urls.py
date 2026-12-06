from django.urls import path
from . import views

urlpatterns = [
    path('select/', views.business_select_view, name='business_select'),
    path('set/<int:business_id>/', views.business_set_view, name='business_set'),
    path('dashboard/', views.business_dashboard_view, name='business_dashboard'),
    path('pending/', views.business_pending_view, name='business_pending'),
    path('profile/', views.business_profile_view, name='business_profile'),
    path('settings/', views.business_settings_view, name='business_settings'),
    # Modules
    path('crm/', views.crm_leads_view, name='business_crm'),
    path('ai-assistant/', views.ai_assistant_view, name='business_ai_assistant'),
    path('knowledge-base/', views.knowledge_base_view, name='business_knowledge_base'),
    path('automation/', views.automation_view, name='business_automation'),
    path('campaigns/', views.campaigns_view, name='business_campaigns'),
    path('content-studio/', views.content_studio_view, name='business_content_studio'),
    path('scheduler/', views.scheduler_view, name='business_scheduler'),
    path('integrations/', views.integrations_view, name='business_integrations'),
    path('help/', views.help_support_view, name='business_help'),
]
