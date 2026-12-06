from django.urls import path
from . import views

urlpatterns = [
    path('', views.contact_list_view, name='contact_list'),
    path('add/', views.contact_create_view, name='contact_create'),
    path('<int:pk>/', views.contact_detail_view, name='contact_detail'),
    path('<int:pk>/edit/', views.contact_update_view, name='contact_update'),
    path('<int:pk>/delete/', views.contact_delete_view, name='contact_delete'),
    path('export/csv/', views.contact_export_csv_view, name='contact_export_csv'),
]
