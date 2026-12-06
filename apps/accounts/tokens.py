from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Token generator for email verification links."""

    def _make_hash_value(self, user, timestamp):
        # Include is_email_verified so the token is invalidated once verified
        return (
            str(user.pk)
            + str(timestamp)
            + str(user.is_email_verified)
        )


email_verification_token = EmailVerificationTokenGenerator()
