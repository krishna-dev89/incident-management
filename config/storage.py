"""Attachment storage selection.

Attachments live on local disk by default. Set ATTACHMENT_S3_BUCKET to store them in an
S3-compatible private bucket instead (Supabase Storage, AWS S3, Cloudflare R2, MinIO, ...).
Hosts such as Render discard local disk on every restart or deploy, so production needs a bucket.
"""

from django.core.exceptions import ImproperlyConfigured

S3_BACKEND = "storages.backends.s3.S3Storage"
FILESYSTEM_BACKEND = "django.core.files.storage.FileSystemStorage"


def build_default_storage(env) -> dict:
    """Return the STORAGES["default"] entry for the given environment mapping."""
    bucket = (env.get("ATTACHMENT_S3_BUCKET") or "").strip()
    if not bucket:
        # No OPTIONS: the location follows settings.MEDIA_ROOT, including test overrides.
        return {"BACKEND": FILESYSTEM_BACKEND}

    access_key = (env.get("ATTACHMENT_S3_ACCESS_KEY_ID") or "").strip()
    secret_key = (env.get("ATTACHMENT_S3_SECRET_ACCESS_KEY") or "").strip()
    if not access_key or not secret_key:
        raise ImproperlyConfigured(
            "ATTACHMENT_S3_BUCKET is set, so ATTACHMENT_S3_ACCESS_KEY_ID and "
            "ATTACHMENT_S3_SECRET_ACCESS_KEY must be set too."
        )

    options = {
        "bucket_name": bucket,
        "access_key": access_key,
        "secret_key": secret_key,
        "region_name": (env.get("ATTACHMENT_S3_REGION") or "").strip() or None,
        "endpoint_url": (env.get("ATTACHMENT_S3_ENDPOINT_URL") or "").strip() or None,
        "signature_version": "s3v4",
        # Path-style URLs work with Supabase and most S3-compatible services.
        "addressing_style": "path",
        # Files are only ever read through the authenticated download view, never by URL,
        # and Supabase's S3 API doesn't support per-object ACLs.
        "default_acl": None,
        "querystring_auth": True,
        "file_overwrite": False,
    }
    return {"BACKEND": S3_BACKEND, "OPTIONS": options}
