import os
import re

from django.conf import settings
from django.core.exceptions import ValidationError

ALLOWED_ATTACHMENT_TYPES: dict[str, set[str]] = {
    ".png": {"image/png"},
    ".jpg": {"image/jpeg", "image/pjpeg"},
    ".jpeg": {"image/jpeg", "image/pjpeg"},
    ".gif": {"image/gif"},
    ".webp": {"image/webp"},
    ".pdf": {"application/pdf"},
    ".txt": {"text/plain"},
    ".log": {"text/plain", "application/octet-stream"},
    ".csv": {"text/csv", "application/vnd.ms-excel", "text/plain"},
    ".json": {"application/json", "text/plain"},
    ".zip": {"application/zip", "application/x-zip-compressed"},
    ".doc": {"application/msword", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
    },
    ".xls": {"application/vnd.ms-excel", "application/octet-stream"},
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
    },
}

# Magic byte signatures for common binary formats to guard against extension spoofing
MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".pdf": (b"%PDF-",),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".docx": (b"PK\x03\x04",),
    ".xlsx": (b"PK\x03\x04",),
}

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_filename(filename: str) -> str:
    base = os.path.basename(filename or "attachment")
    cleaned = _SAFE_NAME_RE.sub("_", base).strip(" ._")
    if not cleaned:
        cleaned = "attachment"
    return cleaned[:200]


def validate_attachment_file(uploaded_file, *, existing_count: int = 0) -> tuple[str, str]:
    """Validate extension, MIME type, magic bytes, file size, and incident attachment count."""
    max_count = getattr(settings, "MAX_ATTACHMENTS_PER_INCIDENT", 10)
    if existing_count >= max_count:
        raise ValidationError(f"Maximum of {max_count} attachments per incident reached.")

    max_mb = getattr(settings, "MAX_ATTACHMENT_SIZE_MB", 5)
    max_bytes = max_mb * 1024 * 1024
    if uploaded_file.size > max_bytes:
        raise ValidationError(f"File exceeds the {max_mb} MB size limit.")
    if uploaded_file.size <= 0:
        raise ValidationError("Empty files cannot be attached.")

    clean_name = sanitize_filename(uploaded_file.name)
    _, ext = os.path.splitext(clean_name)
    ext = ext.lower()

    if ext not in ALLOWED_ATTACHMENT_TYPES:
        allowed_list = ", ".join(sorted(ALLOWED_ATTACHMENT_TYPES.keys()))
        raise ValidationError(f"File type '{ext or 'unknown'}' is not allowed. Allowed types: {allowed_list}.")

    content_type = (getattr(uploaded_file, "content_type", "") or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_ATTACHMENT_TYPES[ext]:
        raise ValidationError(
            f"File content type '{content_type}' does not match extension '{ext}'."
        )

    expected_magic = MAGIC_SIGNATURES.get(ext)
    if expected_magic:
        pos = uploaded_file.tell()
        header = uploaded_file.read(16)
        uploaded_file.seek(pos)
        if not any(header.startswith(sig) for sig in expected_magic):
            raise ValidationError(
                f"File contents do not match the expected format for '{ext}'."
            )

    if ext == ".webp":
        pos = uploaded_file.tell()
        header = uploaded_file.read(12)
        uploaded_file.seek(pos)
        if not (len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"):
            raise ValidationError("File contents do not match the expected WEBP image format.")

    return clean_name, content_type or "application/octet-stream"
