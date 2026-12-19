"""
Django settings for config project.

Supports:
- Supabase PostgreSQL (via DATABASE_URL with automatic SSL and pooler support)
- Direct PostgreSQL (via DB_ENGINE=postgresql and POSTGRES_* variables)
- Local SQLite fallback when no PostgreSQL configuration is set
"""

import os
from pathlib import Path
from urllib.parse import urlparse

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

from config.storage import build_default_storage

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _env_list(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# Environment & security
DEBUG = _env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "django-insecure-local-dev-only-change-in-production"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY environment variable must be set when DJANGO_DEBUG is false."
        )

ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
render_hostname = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
if render_hostname and render_hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(render_hostname)

CSRF_TRUSTED_ORIGINS = _env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")
if render_hostname:
    render_origin = f"https://{render_hostname}"
    if render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(render_origin)


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "incidents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "accounts.middleware.ActiveUserRequiredMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database configuration
# 1. Supabase / hosted PostgreSQL via DATABASE_URL
# 2. Local / custom PostgreSQL via DB_ENGINE=postgresql
# 3. Local SQLite fallback

database_url = os.getenv("DATABASE_URL", "").strip()
if database_url:
    parsed_db = urlparse(database_url)
    db_host = (parsed_db.hostname or "").lower()
    is_local_db = db_host in {"127.0.0.1", "localhost", "::1", "postgres", "db"}
    is_supabase_pooler = (
        "pooler.supabase.com" in db_host or parsed_db.port == 6543
    )

    ssl_require = _env_bool("DB_SSL_REQUIRE", default=not is_local_db)
    conn_max_age = _env_int("DB_CONN_MAX_AGE", default=0 if is_supabase_pooler else 600)

    db_config = dj_database_url.config(
        default=database_url,
        conn_max_age=conn_max_age,
        conn_health_checks=True,
        ssl_require=ssl_require,
    )

    if is_supabase_pooler or _env_bool("DB_DISABLE_SERVER_SIDE_CURSORS", default=False):
        db_config["DISABLE_SERVER_SIDE_CURSORS"] = True

    DATABASES = {"default": db_config}
elif os.getenv("DB_ENGINE", "sqlite").strip().lower() == "postgresql":
    pg_options = {}
    if _env_bool("DB_SSL_REQUIRE", default=False):
        pg_options["sslmode"] = "require"

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "incident_management"),
            "USER": os.getenv("POSTGRES_USER", "incident_app"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "incident_app_password"),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "5432"),
            "CONN_MAX_AGE": _env_int("DB_CONN_MAX_AGE", default=600),
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": pg_options,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# Static files (CSS, JavaScript, Images)

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Private attachment storage (never served publicly; streamed via authenticated view).
# Local disk by default; set ATTACHMENT_S3_BUCKET (see config/storage.py) to use a private bucket.
MEDIA_ROOT = Path(os.getenv("DJANGO_MEDIA_ROOT", str(BASE_DIR / "private_media")))
MAX_ATTACHMENT_SIZE_MB = _env_int("MAX_ATTACHMENT_SIZE_MB", default=5)
MAX_ATTACHMENTS_PER_INCIDENT = _env_int("MAX_ATTACHMENTS_PER_INCIDENT", default=10)

STORAGES = {
    "default": build_default_storage(os.environ),
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}


# Proxy, HTTPS, Cookie, and Security Header settings

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = _env_bool("DJANGO_USE_X_FORWARDED_HOST", default=False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = _env_int("DJANGO_SESSION_COOKIE_AGE", default=60 * 60 * 8)  # 8 hours
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"

if not DEBUG:
    SECURE_SSL_REDIRECT = _env_bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
    # Keep Render internal HTTP health checks working without 301 redirects
    SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = _env_int("DJANGO_SECURE_HSTS_SECONDS", default=31536000)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
else:
    SECURE_SSL_REDIRECT = False
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False


# Email configuration (Django 6.1 MAILERS)

DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Service Desk <no-reply@servicedesk.local>")
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)
SITE_BASE_URL = os.getenv("SITE_BASE_URL", "").rstrip("/")
if not SITE_BASE_URL and render_hostname:
    SITE_BASE_URL = f"https://{render_hostname}"

_email_backend = os.getenv("EMAIL_BACKEND", "").strip()
_email_host = os.getenv("EMAIL_HOST", "").strip()

if _email_backend:
    _mailer_options = {}
    if "smtp" in _email_backend.lower() and _email_host:
        _mailer_options = {
            "host": _email_host,
            "port": _env_int("EMAIL_PORT", default=587),
            "username": os.getenv("EMAIL_HOST_USER", ""),
            "password": os.getenv("EMAIL_HOST_PASSWORD", ""),
            "use_tls": _env_bool("EMAIL_USE_TLS", default=True),
            "use_ssl": _env_bool("EMAIL_USE_SSL", default=False),
            "timeout": _env_int("EMAIL_TIMEOUT", default=10),
        }
    MAILERS = {
        "default": {
            "BACKEND": _email_backend,
            "OPTIONS": _mailer_options,
        }
    }
elif _email_host:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": _email_host,
                "port": _env_int("EMAIL_PORT", default=587),
                "username": os.getenv("EMAIL_HOST_USER", ""),
                "password": os.getenv("EMAIL_HOST_PASSWORD", ""),
                "use_tls": _env_bool("EMAIL_USE_TLS", default=True),
                "use_ssl": _env_bool("EMAIL_USE_SSL", default=False),
                "timeout": _env_int("EMAIL_TIMEOUT", default=10),
            },
        }
    }
else:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.console.EmailBackend",
        }
    }


# Authentication & Session Management

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "incident_list"
LOGOUT_REDIRECT_URL = "login"

SESSION_ENGINE = os.getenv("DJANGO_SESSION_ENGINE", "django.contrib.sessions.backends.db")
REQUIRE_ACCOUNT_ACTIVATION = _env_bool("REQUIRE_ACCOUNT_ACTIVATION", default=True)
PASSWORD_RESET_TIMEOUT = _env_int("PASSWORD_RESET_TIMEOUT", default=60 * 60 * 24)  # 24 hours


# Structured Logging

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        }
    },
    "root": {
        "handlers": ["console"],
        "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "incidents": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "accounts": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
