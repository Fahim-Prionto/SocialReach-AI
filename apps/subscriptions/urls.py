"""URL patterns for Subscriptions, Billing & SaaS Plan Management."""
from django.urls import path
from apps.subscriptions import views

urlpatterns = [
    # Business Billing UI
    path('', views.subscription_overview_view, name='subscription_overview'),
    path('plans/', views.subscription_plans_view, name='subscription_plans'),
    path('checkout/', views.subscription_checkout_view, name='subscription_checkout'),
    path('downgrade/', views.subscription_downgrade_view, name='subscription_downgrade'),
    path('cancel/', views.subscription_cancel_view, name='subscription_cancel'),
    path('reactivate/', views.subscription_reactivate_view, name='subscription_reactivate'),
    path('billing-settings/', views.subscription_billing_settings_view, name='subscription_billing_settings'),
    path('invoices/<int:invoice_id>/pdf/', views.subscription_invoice_pdf_view, name='subscription_invoice_pdf'),

    # Payment Gateway Webhook
    path('webhooks/<str:provider>/', views.subscription_webhook_view, name='subscription_webhook'),

    # Super Admin Billing & Plan Administration
    path('admin/', views.superadmin_billing_view, name='superadmin_billing'),
    path('admin/plans/create/', views.superadmin_plan_create_view, name='superadmin_plan_create'),
    path('admin/plans/<int:plan_id>/feature/', views.superadmin_plan_feature_save_view, name='superadmin_plan_feature_save'),
    path('admin/plans/<int:plan_id>/action/', views.superadmin_plan_action_view, name='superadmin_plan_action'),
    path('admin/payments/<int:tx_id>/verify/', views.superadmin_payment_verify_view, name='superadmin_payment_verify'),
    path('admin/businesses/<int:business_id>/action/', views.superadmin_subscription_action_view, name='superadmin_subscription_action'),
]
