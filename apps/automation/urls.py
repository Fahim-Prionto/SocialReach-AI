"""
URL Configuration for SocialReach AI Automation & Workflow Builder.
Routes dashboard, builder canvas, workflow CRUD, templates, execution telemetry, and REST APIs.
"""
from __future__ import annotations

from django.urls import path

from apps.automation import views

urlpatterns = [
    # 1. Automation Dashboard
    path('', views.automation_dashboard_view, name='business_automation'),
    path('dashboard/', views.automation_dashboard_view, name='automation_dashboard'),

    # 2. Workflow Management
    path('workflows/', views.workflow_list_view, name='automation_workflows'),
    path('workflows/create/', views.workflow_create_view, name='automation_workflow_create'),
    path('workflows/<int:workflow_id>/duplicate/', views.workflow_duplicate_view, name='automation_workflow_duplicate'),
    path('workflows/<int:workflow_id>/delete/', views.workflow_delete_view, name='automation_workflow_delete'),
    path('workflows/<int:workflow_id>/status/', views.workflow_toggle_status_view, name='automation_workflow_toggle_status'),

    # 3. Visual Workflow Builder Canvas
    path('builder/<int:workflow_id>/', views.workflow_builder_view, name='automation_workflow_builder'),
    path('builder/<int:workflow_id>/save/', views.workflow_save_definition_api, name='automation_workflow_save'),
    path('builder/<int:workflow_id>/test/', views.workflow_test_run_api, name='automation_workflow_test'),

    # 4. Template Gallery
    path('templates/', views.workflow_templates_view, name='automation_templates'),
    path('templates/<str:template_id>/instantiate/', views.workflow_instantiate_template_view, name='automation_template_instantiate'),

    # 5. Executions Telemetry & Detail
    path('executions/', views.workflow_executions_view, name='automation_executions'),
    path('executions/<int:execution_id>/', views.workflow_execution_detail_view, name='automation_execution_detail'),
    path('executions/<int:execution_id>/retry/', views.workflow_execution_retry_view, name='automation_execution_retry'),

    # 6. Business Automation Settings
    path('settings/', views.automation_settings_view, name='automation_settings'),
]
