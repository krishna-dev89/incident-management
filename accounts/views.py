import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordChangeDoneView,
    PasswordChangeView,
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from .forms import (
    ProfileUpdateForm,
    ResendActivationForm,
    ServiceDeskLoginForm,
    ServiceDeskPasswordResetForm,
    SignUpForm,
)
from .models import User
from .tokens import account_activation_token, email_change_token

logger = logging.getLogger(__name__)


def _build_absolute_url(request, path: str) -> str:
    if settings.SITE_BASE_URL:
        return f"{settings.SITE_BASE_URL}{path}"
    return request.build_absolute_uri(path)


def send_activation_email(request, user: User) -> bool:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = account_activation_token.make_token(user)
    activation_path = reverse("activate_account", kwargs={"uidb64": uid, "token": token})
    activation_url = _build_absolute_url(request, activation_path)

    context = {
        "user": user,
        "activation_url": activation_url,
    }
    subject = render_to_string("registration/activation_subject.txt", context).strip()
    text_body = render_to_string("registration/activation_email.txt", context)
    html_body = render_to_string("registration/activation_email.html", context)

    try:
        message = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[user.email],
        )
        message.attach_alternative(html_body, "text/html")
        message.send(fail_silently=False)
        return True
    except Exception:
        logger.exception("Failed to send activation email to user %s", user.pk)
        return False


def send_email_change_confirmation(request, user: User) -> bool:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_change_token.make_token(user)
    path = reverse("confirm_email_change", kwargs={"uidb64": uid, "token": token})
    context = {"user": user, "confirm_url": _build_absolute_url(request, path)}
    try:
        message = EmailMultiAlternatives(
            subject="Confirm your new IT Service Desk email address",
            body=render_to_string("registration/email_change_email.txt", context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[user.pending_email],
        )
        message.attach_alternative(
            render_to_string("registration/email_change_email.html", context), "text/html"
        )
        message.send(fail_silently=False)
        return True
    except Exception:
        logger.exception("Failed to send email change confirmation to user %s", user.pk)
        return False


class ServiceDeskLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = ServiceDeskLoginForm
    redirect_authenticated_user = True


class ServiceDeskLogoutView(LogoutView):
    next_page = "login"


class ServiceDeskPasswordResetView(PasswordResetView):
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.txt"
    html_email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    form_class = ServiceDeskPasswordResetForm
    success_url = reverse_lazy("password_reset_done")


class ServiceDeskPasswordResetDoneView(PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"


class ServiceDeskPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")


class ServiceDeskPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "registration/password_reset_complete.html"


class ServiceDeskPasswordChangeView(PasswordChangeView):
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("password_change_done")


class ServiceDeskPasswordChangeDoneView(PasswordChangeDoneView):
    template_name = "registration/password_change_done.html"


def signup(request):
    if request.user.is_authenticated:
        return redirect("incident_list")

    if request.method == "POST":
        form = SignUpForm(request.POST)
        if form.is_valid():
            user = form.save()
            if settings.REQUIRE_ACCOUNT_ACTIVATION:
                sent = send_activation_email(request, user)
                if sent:
                    messages.success(
                        request,
                        "Account created! Check your email for an activation link to sign in.",
                    )
                else:
                    messages.warning(
                        request,
                        "Account created, but we could not send the activation email right now. "
                        "Please use 'Resend activation' or contact support.",
                    )
                return redirect("activation_sent")
            login(request, user)
            messages.success(request, "Welcome to IT Service Desk.")
            return redirect("incident_list")
    else:
        form = SignUpForm()

    return render(
        request,
        "registration/signup.html",
        {"form": form, "require_activation": settings.REQUIRE_ACCOUNT_ACTIVATION},
    )


def activation_sent(request):
    return render(request, "registration/activation_sent.html")


def activate_account(request, uidb64: str, token: str):
    user = None
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    # Only allow activation if account has never been verified (never reactivate admin-suspended accounts)
    if (
        user is not None
        and not user.email_verified
        and not user.is_active
        and account_activation_token.check_token(user, token)
    ):
        user.is_active = True
        user.email_verified = True
        user.activated_at = timezone.now()
        user.save(update_fields=["is_active", "email_verified", "activated_at", "deactivated_at"])
        messages.success(request, "Your account is now active. You can sign in.")
        return redirect("login")

    return render(request, "registration/activation_invalid.html", status=400)


def confirm_email_change(request, uidb64: str, token: str):
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if (
        user is None
        or not user.is_active
        or not user.pending_email
        or not email_change_token.check_token(user, token)
        or User.objects.filter(email__iexact=user.pending_email).exclude(pk=user.pk).exists()
    ):
        return render(request, "registration/email_change_invalid.html", status=400)

    user.email = user.pending_email
    user.pending_email = ""
    user.email_verified = True
    user.save(update_fields=["email", "pending_email", "email_verified"])
    messages.success(request, "Your new email address is confirmed.")
    return redirect("profile" if request.user.is_authenticated else "login")


def resend_activation(request):
    if request.user.is_authenticated:
        return redirect("incident_list")

    if request.method == "POST":
        form = ResendActivationForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"].strip().lower()
            user = User.objects.filter(email__iexact=email, is_active=False, email_verified=False).first()
            if user is not None:
                send_activation_email(request, user)
            # Always show the same message to prevent account enumeration
            messages.success(
                request,
                "If an unactivated account matches that email, a new activation link has been sent.",
            )
            return redirect("activation_sent")
    else:
        form = ResendActivationForm()

    return render(request, "registration/resend_activation.html", {"form": form})


@login_required
def profile(request):
    if request.method == "POST":
        form = ProfileUpdateForm(request.POST, instance=request.user)
        if form.is_valid():
            user = form.save()
            if not form.email_needs_confirmation:
                messages.success(request, "Profile updated.")
            elif send_email_change_confirmation(request, user):
                messages.success(
                    request,
                    f"Profile updated. Open the link sent to {user.pending_email} to confirm your new email.",
                )
            else:
                messages.warning(
                    request,
                    "Profile updated, but we could not send the confirmation email. "
                    "Your email is unchanged; please try again later.",
                )
            return redirect("profile")
    else:
        form = ProfileUpdateForm(instance=request.user)

    return render(
        request,
        "accounts/profile.html",
        {"form": form},
    )
