from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.db import transaction

from apps.accounts.email_utils import send_verification_email
from apps.accounts.forms import BusinessRegistrationForm, LoginForm
from apps.accounts.tokens import email_verification_token


# ---------------------------------------------------------------------------
# Helper: role-based redirect
# ---------------------------------------------------------------------------

def role_redirect(user):
    """Return an HttpResponseRedirect based on the user's role."""
    User = get_user_model()
    if user.is_super_admin:
        return HttpResponseRedirect("/superadmin/dashboard/")
    elif user.is_business_admin:
        return HttpResponseRedirect("/business/dashboard/")
    elif user.is_team_member:
        return HttpResponseRedirect("/team/dashboard/")
    return HttpResponseRedirect("/login/")


def _render_landing(request):
    from apps.subscriptions.models import SubscriptionPlan
    from apps.superadmin.models import PlatformSettings

    ps = PlatformSettings.get_solo()
    plans = SubscriptionPlan.objects.filter(
        is_active=True, is_public=True
    ).prefetch_related('features', 'prices').order_by('display_order', 'name')
    return render(request, "public/landing.html", {"ps": ps, "plans": plans})


def home_view(request):
    """Root URL: authenticated users go to role dashboard; visitors see the SaaS landing & pricing page."""
    if request.user.is_authenticated:
        return role_redirect(request.user)
    return _render_landing(request)


def public_pricing_view(request):
    """Public landing & subscription pricing page accessible anytime."""
    return _render_landing(request)


def privacy_policy_view(request):
    """Public Privacy Policy & Meta User Data Deletion instructions page."""
    from apps.superadmin.models import PlatformSettings

    ps = PlatformSettings.get_solo()
    return render(
        request,
        "public/privacy_policy.html",
        {
            "ps": ps,
            "focus_data_deletion": request.path.rstrip("/").endswith("data-deletion"),
        },
    )


def terms_of_service_view(request):
    """Public Terms of Service page."""
    from apps.superadmin.models import PlatformSettings

    ps = PlatformSettings.get_solo()
    return render(request, "public/terms_of_service.html", {"ps": ps})


# ---------------------------------------------------------------------------
# Auth views
# ---------------------------------------------------------------------------

def login_view(request):
    # Already authenticated — send to appropriate dashboard
    if request.user.is_authenticated:
        return role_redirect(request.user)

    if request.method == "POST":
        form = LoginForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"]
            password = form.cleaned_data["password"]
            remember_me = form.cleaned_data.get("remember_me", False)

            user = authenticate(request, username=email, password=password)

            if user is not None:
                if not user.is_active:
                    form.add_error(None, "Your account has been deactivated.")
                    return render(request, "authentication/login.html", {"form": form})
                auth_login(request, user)
                # Session expiry: 0 = browser-session, else 2 weeks
                if not remember_me:
                    request.session.set_expiry(0)
                else:
                    request.session.set_expiry(60 * 60 * 24 * 14)  # 2 weeks
                return role_redirect(user)
            else:
                # Check if user exists with this password but is deactivated
                User = get_user_model()
                try:
                    deactivated = User.objects.get(email__iexact=email)
                    if deactivated.check_password(password) and not deactivated.is_active:
                        form.add_error(None, "Your account has been deactivated.")
                        return render(request, "authentication/login.html", {"form": form})
                except User.DoesNotExist:
                    pass

                # Generic message — never reveal which field failed
                form.add_error(None, "Invalid email or password.")
    else:
        form = LoginForm()

    return render(request, "authentication/login.html", {"form": form})


def logout_view(request):
    if request.method == "POST":
        auth_logout(request)
    return redirect("login")


def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        form = BusinessRegistrationForm(request.POST)
        if form.is_valid():
            User = get_user_model()
            # Lazy import to avoid circular dependency issues at module level
            from apps.businesses.models import Business, BusinessMembership

            with transaction.atomic():
                # a) Create the user
                user = User.objects.create_user(
                    email=form.cleaned_data["email"],
                    password=form.cleaned_data["password1"],
                    first_name=form.cleaned_data["first_name"],
                    last_name=form.cleaned_data["last_name"],
                    phone_number=form.cleaned_data.get("phone_number", ""),
                    role=User.Role.BUSINESS_ADMIN,
                    is_active=True,
                    is_email_verified=False,
                )

                # b) Create the Business
                business = Business.objects.create(
                    name=form.cleaned_data["business_name"],
                    email=user.email,
                    owner=user,
                    status="PENDING",
                    is_active=False,
                )

                # c) Create BusinessMembership
                BusinessMembership.objects.create(
                    business=business,
                    user=user,
                    role="BUSINESS_ADMIN",
                    status="ACTIVE",
                    joined_at=timezone.now(),
                )

            # d) Send verification email — failure must not break registration
            try:
                send_verification_email(request, user)
            except Exception:
                pass  # Log via Django's internal logger in production; never print tokens

            return redirect("registration_success")
    else:
        form = BusinessRegistrationForm()

    return render(request, "authentication/register.html", {"form": form})


def registration_success_view(request):
    return render(request, "authentication/registration_success.html")


def email_verify_sent_view(request):
    return render(request, "authentication/email_verification_sent.html")


def email_verify_view(request, uidb64, token):
    User = get_user_model()
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and email_verification_token.check_token(user, token):
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])
        return redirect("email_verify_success")

    return render(request, "authentication/email_verification_failed.html")


def email_verify_success_view(request):
    return render(request, "authentication/email_verification_success.html")


def resend_verification_view(request):
    if request.method != "POST":
        return redirect("login")

    if not request.user.is_authenticated:
        return redirect("login")

    if request.user.is_email_verified:
        return redirect("dashboard")

    # Throttle: allow at most one resend per 60 seconds
    import time
    last_sent = request.session.get("last_verification_email_sent")
    now_ts = time.time()
    if last_sent and (now_ts - last_sent) < 60:
        return redirect("email_verify_sent")

    try:
        send_verification_email(request, request.user)
        request.session["last_verification_email_sent"] = now_ts
    except Exception:
        pass  # Silently fail; never print tokens

    return redirect("email_verify_sent")


@login_required
def dashboard_redirect_view(request):
    return role_redirect(request.user)



@login_required
def user_profile_view(request):
    """View and update current user's profile."""
    from apps.accounts.forms import UserProfileForm
    from django.contrib import messages

    if request.method == "POST":
        form = UserProfileForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Your profile has been updated successfully.")
            return redirect("user_profile")
    else:
        form = UserProfileForm(instance=request.user)

    return render(request, "accounts/user_profile.html", {
        "form": form,
    })
