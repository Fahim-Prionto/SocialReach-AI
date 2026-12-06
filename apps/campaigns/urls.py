"""URL patterns for Campaign Management module."""
from django.urls import path
from apps.campaigns import views

urlpatterns = [
    # Dashboard & List
    path('', views.campaign_dashboard, name='campaign_dashboard'),
    path('', views.campaign_dashboard, name='business_campaigns'),
    path('list/', views.campaign_dashboard, name='campaign_list'),

    # Wizard / Create / Edit
    path('new/', views.campaign_create, name='campaign_create'),
    path('<int:pk>/edit/', views.campaign_edit, name='campaign_edit'),
    path('<int:pk>/', views.campaign_detail, name='campaign_detail'),
    path('<int:pk>/analytics/', views.campaign_analytics, name='campaign_analytics'),

    # Actions
    path('<int:pk>/schedule/', views.campaign_schedule, name='campaign_schedule'),
    path('<int:pk>/pause/', views.campaign_pause, name='campaign_pause'),
    path('<int:pk>/resume/', views.campaign_resume, name='campaign_resume'),
    path('<int:pk>/cancel/', views.campaign_cancel, name='campaign_cancel'),
    path('<int:pk>/duplicate/', views.campaign_duplicate, name='campaign_duplicate'),
    path('<int:pk>/delete/', views.campaign_delete, name='campaign_delete'),
    path('<int:pk>/approve/', views.campaign_approve, name='campaign_approve'),
    path('<int:pk>/reject/', views.campaign_reject, name='campaign_reject'),

    # AJAX & AI
    path('api/preview-audience/', views.api_preview_audience, name='campaign_api_preview_audience'),
    path('api/ai-generate/', views.api_ai_generate, name='campaign_api_ai_generate'),
    path('api/ai-rewrite/', views.api_ai_rewrite, name='campaign_api_ai_rewrite'),

    # Templates
    path('templates/', views.template_list, name='campaign_template_list'),
    path('templates/new/', views.template_create, name='campaign_template_create'),
    path('templates/<int:pk>/edit/', views.template_edit, name='campaign_template_edit'),
    path('templates/<int:pk>/delete/', views.template_delete, name='campaign_template_delete'),

    # Audience Segments
    path('segments/', views.segment_list, name='campaign_segment_list'),
    path('segments/new/', views.segment_create, name='campaign_segment_create'),
    path('segments/<int:pk>/delete/', views.segment_delete, name='campaign_segment_delete'),

    # Suppression / Opt-out
    path('suppression/', views.suppression_list, name='campaign_suppression_list'),
    path('suppression/add/', views.suppression_add, name='campaign_suppression_add'),
    path('suppression/<int:pk>/remove/', views.suppression_remove, name='campaign_suppression_remove'),

    # Attachments
    path('<int:pk>/attachments/upload/', views.campaign_attachment_upload, name='campaign_attachment_upload'),
    path('<int:campaign_pk>/attachments/<int:att_pk>/download/', views.campaign_attachment_download, name='campaign_attachment_download'),
    path('<int:campaign_pk>/attachments/<int:att_pk>/delete/', views.campaign_attachment_delete, name='campaign_attachment_delete'),

    # Settings
    path('settings/', views.campaign_settings_view, name='campaign_settings'),
]
