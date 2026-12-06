from django.conf import settings
from django.core.mail import send_mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.tokens import email_verification_token


def send_verification_email(request, user):
    """
    Send an email-verification link to *user*.
    Never logs or prints the token.
    """
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)

    verify_url = request.build_absolute_uri(
        f"/email/verify/{uid}/{token}/"
    )

    subject = "Verify your email \u2014 SocialReach AI"
    message = (
        f"Hi {user.first_name or user.email},\n\n"
        "Thank you for registering with SocialReach AI.\n"
        "Please verify your email address by clicking the link below:\n\n"
        f"{verify_url}\n\n"
        "This link will expire after a short time. "
        "If you did not register, you can safely ignore this email.\n\n"
        "The SocialReach AI Team"
    )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_business_status_email(user, business, status):
    """
    Notify the business owner of an approval/rejection decision.
    *status* should be one of APPROVED, REJECTED, SUSPENDED.
    Never logs or prints tokens or passwords.
    """
    status_upper = status.upper()

    if status_upper == "APPROVED":
        subject = f"Your business \u201c{business.name}\u201d has been approved \u2014 SocialReach AI"
        message = (
            f"Hi {user.first_name or user.email},\n\n"
            f"Great news! Your business \u201c{business.name}\u201d has been approved on SocialReach AI.\n"
            "You can now log in and start using the platform.\n\n"
            "The SocialReach AI Team"
        )
    elif status_upper == "REJECTED":
        subject = f"Your business \u201c{business.name}\u201d application \u2014 SocialReach AI"
        message = (
            f"Hi {user.first_name or user.email},\n\n"
            f"Unfortunately, your business \u201c{business.name}\u201d application could not be approved at this time.\n"
            "Please contact our support team if you have any questions.\n\n"
            "The SocialReach AI Team"
        )
    elif status_upper == "SUSPENDED":
        subject = f"Your business \u201c{business.name}\u201d has been suspended \u2014 SocialReach AI"
        message = (
            f"Hi {user.first_name or user.email},\n\n"
            f"Your business \u201c{business.name}\u201d has been suspended on SocialReach AI.\n"
            "Please contact our support team for more information.\n\n"
            "The SocialReach AI Team"
        )
    else:
        subject = f"Update regarding \u201c{business.name}\u201d \u2014 SocialReach AI"
        message = (
            f"Hi {user.first_name or user.email},\n\n"
            f"There has been an update to your business \u201c{business.name}\u201d on SocialReach AI.\n"
            "Please log in to review the status.\n\n"
            "The SocialReach AI Team"
        )

    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )
