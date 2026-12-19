from django.contrib.auth.tokens import PasswordResetTokenGenerator


class AccountActivationTokenGenerator(PasswordResetTokenGenerator):
    """Single-use token that invalidates once the user activates or changes email."""

    def _make_hash_value(self, user, timestamp):
        return (
            f"{user.pk}{timestamp}{user.is_active}{user.email_verified}"
            f"{user.email}{user.password}"
        )


account_activation_token = AccountActivationTokenGenerator()
