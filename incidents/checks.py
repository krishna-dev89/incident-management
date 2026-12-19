from django.conf import settings
from django.core.checks import Tags, Warning, register

from config.storage import FILESYSTEM_BACKEND


@register(Tags.security, deploy=True)
def check_attachment_storage(app_configs, **kwargs):
    if settings.STORAGES["default"]["BACKEND"] != FILESYSTEM_BACKEND:
        return []
    return [
        Warning(
            "Attachments are stored on local disk.",
            hint=(
                "Most hosts, including Render, wipe local disk on every restart or deploy, "
                "which deletes uploaded files. Set ATTACHMENT_S3_BUCKET and the related "
                "ATTACHMENT_S3_* variables to use a private bucket."
            ),
            id="incidents.W001",
        )
    ]
