"""URL patterns for Advanced Analytics & Business Intelligence."""
from django.urls import path
from apps.analytics import views

urlpatterns = [
    path('', views.overview_view, name='business_analytics'),
    path('overview/', views.overview_view, name='analytics_overview'),
    path('customers/', views.customers_view, name='analytics_customers'),
    path('inbox/', views.inbox_view, name='analytics_inbox'),
    path('ai/', views.ai_view, name='analytics_ai'),
    path('campaigns/', views.campaigns_view, name='analytics_campaigns'),
    path('crm/', views.crm_view, name='analytics_crm'),
    path('automation/', views.automation_view, name='analytics_automation'),
    path('social/', views.social_view, name='analytics_social'),
    path('team/', views.team_view, name='analytics_team'),

    # Custom Reports
    path('reports/', views.custom_reports_view, name='analytics_custom_reports'),
    path('reports/create/', views.custom_report_create_view, name='analytics_custom_report_create'),
    path('reports/<int:pk>/run/', views.custom_report_run_view, name='analytics_custom_report_run'),
    path('reports/<int:pk>/delete/', views.custom_report_delete_view, name='analytics_custom_report_delete'),

    # Export Center
    path('exports/', views.exports_view, name='analytics_exports'),
    path('exports/create/', views.export_create_view, name='analytics_export_create'),
    path('exports/download/<str:token>/', views.export_download_view, name='analytics_export_download'),
]
