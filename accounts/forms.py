from django import forms
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Role, User


class SignUpForm(UserCreationForm):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
    )
    first_name = forms.CharField(
        required=False,
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "given-name"}),
    )
    last_name = forms.CharField(
        required=False,
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "family-name"}),
    )

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email")
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control", "autocomplete": "username"}),
        }

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email address already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.first_name = self.cleaned_data.get("first_name", "").strip()
        user.last_name = self.cleaned_data.get("last_name", "").strip()
        # Public signup must ALWAYS create only End Users.
        user.role = Role.END_USER
        user.is_staff = False
        user.is_superuser = False
        user.support_team = None
        if settings.REQUIRE_ACCOUNT_ACTIVATION:
            user.is_active = False
            user.email_verified = False
        else:
            user.is_active = True
            user.email_verified = True
            user.activated_at = timezone.now()
        if commit:
            user.save()
        return user


class ServiceDeskLoginForm(AuthenticationForm):
    """Login form with explicit, safe handling for inactive and unverified accounts."""

    username = forms.CharField(
        widget=forms.TextInput(attrs={"class": "form-control", "autofocus": True, "autocomplete": "username"}),
    )
    password = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
    )

    error_messages = {
        "invalid_login": "Invalid username or password. Please try again.",
        "inactive": "Your account has been deactivated. Please contact an administrator.",
        "unverified": "Your account is awaiting email activation. Check your inbox or request a new activation link.",
    }

    def clean(self):
        username = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")

        if username is not None and password:
            self.user_cache = authenticate(
                self.request,
                username=username,
                password=password,
            )
            if self.user_cache is None:
                # Only reveal inactive/unverified state when password matches the stored hash
                candidate = User.objects.filter(username=username).first()
                if candidate and not candidate.is_active and candidate.check_password(password):
                    if not candidate.email_verified:
                        raise ValidationError(
                            self.error_messages["unverified"],
                            code="unverified",
                        )
                    raise ValidationError(
                        self.error_messages["inactive"],
                        code="inactive",
                    )
                raise self.get_invalid_login_error()
            else:
                self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data

    def confirm_login_allowed(self, user):
        if not user.is_active:
            if not user.email_verified:
                raise ValidationError(self.error_messages["unverified"], code="unverified")
            raise ValidationError(self.error_messages["inactive"], code="inactive")


class ResendActivationForm(forms.Form):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": "you@company.com"}),
    )


class ServiceDeskPasswordResetForm(PasswordResetForm):
    """Password reset form restricted to active, verified accounts."""

    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
    )

    def get_users(self, email):
        return (
            user
            for user in User.objects.filter(
                email__iexact=email,
                is_active=True,
            )
            if user.has_usable_password()
        )


class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "job_title")
        widgets = {
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "job_title": forms.TextInput(attrs={"class": "form-control"}),
        }

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if not email:
            raise ValidationError("Email address is required.")
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Another account is already using this email address.")
        return email

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._current_email = self.instance.email
        self.email_needs_confirmation = False

    def save(self, commit=True):
        user = super().save(commit=False)
        new_email = self.cleaned_data["email"]
        if new_email == self._current_email.lower():
            user.email = self._current_email
        elif settings.REQUIRE_ACCOUNT_ACTIVATION:
            user.email = self._current_email
            user.pending_email = new_email
            self.email_needs_confirmation = True
        else:
            user.pending_email = ""
        if commit:
            user.save()
        return user
