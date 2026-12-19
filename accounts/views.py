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
from .tokens import account_activation_token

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
            form.save()
            messages.success(request, "Profile updated.")
            return redirect("profile")
    else:
        form = ProfileUpdateForm(instance=request.user)

    return render(
        request,
        "accounts/profile.html",
        {"form": form},
    )
