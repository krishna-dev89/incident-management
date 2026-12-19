from django.contrib.auth.tokens import PasswordResetTokenGenerator


class AccountActivationTokenGenerator(PasswordResetTokenGenerator):
    """Single-use token that invalidates once the user activates or changes email."""

    def _make_hash_value(self, user, timestamp):
        return (
            f"{user.pk}{timestamp}{user.is_active}{user.email_verified}"
            f"{user.email}{user.password}"
        )


class EmailChangeTokenGenerator(PasswordResetTokenGenerator):
    """Single-use token tied to the exact pending address it was sent to."""

    key_salt = "accounts.tokens.EmailChangeTokenGenerator"

    def _make_hash_value(self, user, timestamp):
        return (
            f"{user.pk}{timestamp}{user.is_active}{user.password}"
            f"|{user.email}|{user.pending_email}"
        )


email_change_token = EmailChangeTokenGenerator()
account_activation_token = AccountActivationTokenGenerator()
