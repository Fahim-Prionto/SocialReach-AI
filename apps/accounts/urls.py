from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home_view, name="home"),
    path("pricing/", views.public_pricing_view, name="public_pricing"),
    path("privacy-policy/", views.privacy_policy_view, name="privacy_policy"),
    path("data-deletion/", views.privacy_policy_view, name="data_deletion"),
    path("terms/", views.terms_of_service_view, name="terms_of_service"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("register/", views.register_view, name="register"),
    path("registration/success/", views.registration_success_view, name="registration_success"),
    path("email/verify/sent/", views.email_verify_sent_view, name="email_verify_sent"),
    path("email/verify/<str:uidb64>/<str:token>/", views.email_verify_view, name="email_verify"),
    path("email/verify/success/", views.email_verify_success_view, name="email_verify_success"),
    path("email/resend/", views.resend_verification_view, name="resend_verification"),
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="authentication/password_reset.html",
            email_template_name="authentication/email/password_reset_email.txt",
            success_url="/password-reset/done/",
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="authentication/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="authentication/password_reset_confirm.html",
            success_url="/reset/done/",
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="authentication/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
    path("dashboard/", views.dashboard_redirect_view, name="dashboard"),
    path("profile/", views.user_profile_view, name="user_profile"),
]
