from django.urls import path
from apps.whatsapp import views

urlpatterns = [
    path('', views.whatsapp_webhook, name='whatsapp_webhook'),
]
