from django.urls import path, include
from . import views

urlpatterns = [
    path('', views.inbox_view, name='unified_inbox'),
    path('api/', include('apps.unified_inbox.api.urls')),
]

