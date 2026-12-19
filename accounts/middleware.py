from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect


class ActiveUserRequiredMiddleware:
    """Immediately invalidate sessions for users deactivated by an admin."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        has_stale_session = (
            hasattr(request, "session")
            and "_auth_user_id" in request.session
            and (user is None or not user.is_authenticated)
        )
        if (user is not None and user.is_authenticated and not user.is_active) or has_stale_session:
            logout(request)
            messages.error(
                request,
                "Your account is inactive or has been deactivated. Please contact an administrator.",
            )
            return redirect("login")
        return self.get_response(request)
