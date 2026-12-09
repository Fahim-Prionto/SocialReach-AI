from django.urls import path
from apps.integrations import views

urlpatterns = [
    # ─── Integrations Center & Accounts ──────────────────────────────────────
    path('', views.integrations_center_view, name='business_integrations'),
    path('accounts/', views.connected_accounts_list, name='connected_accounts'),

    # ─── Facebook & Messenger ────────────────────────────────────────────────
    path('facebook/connect/', views.facebook_connect, name='facebook_connect'),
    path('facebook/manual/', views.facebook_manual_connect, name='facebook_manual_connect'),
    path('facebook/callback/', views.facebook_callback, name='facebook_callback'),
    path('facebook/pages/', views.facebook_page_select, name='facebook_page_select'),
    path('facebook/<int:pk>/verify/', views.facebook_verify, name='facebook_verify'),
    path('facebook/<int:pk>/disconnect/', views.facebook_disconnect, name='facebook_disconnect'),

    # ─── Instagram ───────────────────────────────────────────────────────────
    path('instagram/connect/', views.instagram_connect, name='instagram_connect'),
    path('instagram/callback/', views.instagram_callback, name='instagram_callback'),
    path('instagram/login/connect/', views.instagram_login_connect, name='instagram_login_connect'),
    path('instagram/login/callback/', views.instagram_login_callback, name='instagram_login_callback'),
    path('instagram/<int:pk>/verify/', views.instagram_verify, name='instagram_verify'),
    path('instagram/<int:pk>/disconnect/', views.instagram_disconnect, name='instagram_disconnect'),

    # ─── WhatsApp (Preserved) ────────────────────────────────────────────────
    path('whatsapp/', views.whatsapp_integration_list, name='whatsapp_integration'),
    path('whatsapp/connect/', views.whatsapp_connect, name='whatsapp_connect'),
    path('whatsapp/<int:pk>/verify/', views.whatsapp_verify, name='whatsapp_verify'),
    path('whatsapp/<int:pk>/disconnect/', views.whatsapp_disconnect, name='whatsapp_disconnect'),
]
