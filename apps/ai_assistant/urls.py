from django.urls import path
from apps.ai_assistant import views

urlpatterns = [
    path('', views.ai_settings_view, name='business_ai_assistant'),
    path('test-preview/', views.ai_test_preview_api, name='api_ai_test_preview'),
    path('feedback/', views.ai_feedback_api, name='api_ai_feedback'),
]
