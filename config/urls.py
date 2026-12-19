"""URL configuration for config project."""

import logging

from django.db import connection
from django.http import JsonResponse
from django.urls import include, path

from .admin import service_desk_admin_site

logger = logging.getLogger(__name__)


def health(request):
    """Health check endpoint verifying web process and database connectivity."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        logger.exception("Health check database connectivity failure")
        return JsonResponse(
            {"status": "error", "database": "unreachable"},
            status=503,
        )

    return JsonResponse({"status": "ok", "database": "ok"})


urlpatterns = [
    path("healthz/", health, name="healthz"),
    path("admin/", service_desk_admin_site.urls),
    path("accounts/", include("accounts.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("incidents.urls")),
]
