from django.urls import path
from . import views

urlpatterns = [
    path('', views.team_list_view, name='team_list'),
    path('invite/', views.team_invite_view, name='team_invite'),
    path('<int:membership_id>/role/', views.team_role_update_view, name='team_role_update'),
    path('<int:membership_id>/status/', views.team_status_toggle_view, name='team_status_toggle'),
    path('<int:membership_id>/remove/', views.team_remove_view, name='team_remove'),
    path('invitation/<int:invitation_id>/cancel/', views.team_invitation_cancel_view, name='team_invitation_cancel'),
    path('invitation/<str:token>/', views.team_invitation_accept_view, name='team_invitation_accept'),
]
