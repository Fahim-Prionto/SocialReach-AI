from django.urls import path
from apps.integrations import views

urlpatterns = [
    path('', views.meta_webhook, name='meta_webhook'),
]
