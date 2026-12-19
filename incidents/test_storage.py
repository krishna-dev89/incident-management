import shutil
import tempfile
from unittest.mock import MagicMock, patch

import boto3
from django.core.checks import Warning
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from moto import mock_aws
from storages.backends.s3 import S3Storage

from accounts.models import Role, SupportTeam, User
from config.storage import FILESYSTEM_BACKEND, S3_BACKEND, build_default_storage
from .checks import check_attachment_storage
from .incidents import add_attachment, delete_attachment
from .models import Incident, IncidentAttachment

BUCKET = "test-attachments"
S3_ENV = {
    "ATTACHMENT_S3_BUCKET": BUCKET,
    "ATTACHMENT_S3_ACCESS_KEY_ID": "test-key",
    "ATTACHMENT_S3_SECRET_ACCESS_KEY": "test-secret",
    "ATTACHMENT_S3_REGION": "us-east-1",
}


class StorageConfigurationTests(SimpleTestCase):
    def test_local_disk_is_the_default_and_follows_media_root(self):
        self.assertEqual(build_default_storage({}), {"BACKEND": FILESYSTEM_BACKEND})
        self.assertEqual(build_default_storage({"ATTACHMENT_S3_BUCKET": "  "}), {"BACKEND": FILESYSTEM_BACKEND})

        tmp = tempfile.mkdtemp(prefix="sd_media_check_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with override_settings(MEDIA_ROOT=tmp):
            self.assertEqual(default_storage.location, tmp)

    def test_bucket_selects_private_s3_storage(self):
        config = build_default_storage(
            {**S3_ENV, "ATTACHMENT_S3_ENDPOINT_URL": "https://abc.storage.supabase.co/storage/v1/s3"}
        )
        self.assertEqual(config["BACKEND"], S3_BACKEND)
        options = config["OPTIONS"]
        self.assertEqual(options["bucket_name"], BUCKET)
        self.assertEqual(options["endpoint_url"], "https://abc.storage.supabase.co/storage/v1/s3")
        self.assertIsNone(options["default_acl"])
        self.assertFalse(options["file_overwrite"])

    def test_bucket_without_credentials_fails_at_startup(self):
        for missing in ("ATTACHMENT_S3_ACCESS_KEY_ID", "ATTACHMENT_S3_SECRET_ACCESS_KEY"):
            env = {k: v for k, v in S3_ENV.items() if k != missing}
            with self.assertRaisesMessage(ImproperlyConfigured, "ATTACHMENT_S3_ACCESS_KEY_ID"):
                build_default_storage(env)

    def test_deploy_check_warns_only_for_local_disk(self):
        local = {"default": {"BACKEND": FILESYSTEM_BACKEND}}
        with override_settings(STORAGES={**local, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}):
            warnings = check_attachment_storage(None)
        self.assertEqual([w.id for w in warnings], ["incidents.W001"])
        self.assertIsInstance(warnings[0], Warning)

        bucket = {"default": build_default_storage(S3_ENV), "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
        with override_settings(STORAGES=bucket):
            self.assertEqual(check_attachment_storage(None), [])


class S3AttachmentTests(TestCase):
    """Runs the real upload, download and delete paths against an in-process fake S3."""

    def setUp(self):
        aws = mock_aws()
        aws.start()
        self.addCleanup(aws.stop)
        self.s3 = boto3.client(
            "s3", region_name="us-east-1", aws_access_key_id="test-key", aws_secret_access_key="test-secret"
        )
        self.s3.create_bucket(Bucket=BUCKET)

        storages = {
            "default": build_default_storage(S3_ENV),
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
        }
        override = override_settings(STORAGES=storages)
        override.enable()
        self.addCleanup(override.disable)

        team = SupportTeam.objects.get_or_create(name="Help Desk")[0]
        self.reporter = User.objects.create_user("rep", "rep@example.com", "password")
        self.agent = User.objects.create_user("agent", "agent@example.com", "password", role=Role.AGENT, support_team=team)
        self.incident = Incident.objects.create(
            title="t", description="d", reporter=self.reporter, support_team=team, assignee=self.agent
        )

    def keys(self):
        return [o["Key"] for o in self.s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]

    def upload(self, name=b"error.log", body=b"ERROR: connection timeout\n", **extra):
        return add_attachment(
            self.incident,
            uploaded_by=self.agent,
            uploaded_file=SimpleUploadedFile(name.decode(), body, content_type="text/plain"),
            **extra,
        )

    def test_storage_in_use_is_s3(self):
        field_storage = IncidentAttachment._meta.get_field("file").storage
        self.assertIsInstance(field_storage, S3Storage)
        self.assertEqual(field_storage.bucket_name, BUCKET)

    def test_upload_download_and_access_control_through_the_views(self):
        self.client.force_login(self.agent)
        self.client.post(
            reverse("incident_attachment_upload", args=[self.incident.pk]),
            {"file": SimpleUploadedFile("error.log", b"ERROR: connection timeout\n", content_type="text/plain")},
        )
        self.client.post(
            reverse("incident_attachment_upload", args=[self.incident.pk]),
            {"file": SimpleUploadedFile("notes.txt", b"internal only", content_type="text/plain"), "is_internal": "on"},
        )
        public, internal = (self.incident.attachments.get(is_internal=flag) for flag in (False, True))
        self.assertEqual(len(self.keys()), 2)
        self.assertTrue(all(k.startswith(f"incidents/{self.incident.pk}/") for k in self.keys()))

        self.client.force_login(self.reporter)
        response = self.client.get(reverse("incident_attachment_download", args=[self.incident.pk, public.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"ERROR: connection timeout\n")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

        forbidden = self.client.get(reverse("incident_attachment_download", args=[self.incident.pk, internal.pk]))
        self.assertEqual(forbidden.status_code, 403)

    def test_download_of_a_file_missing_from_the_bucket_is_a_404(self):
        attachment = self.upload()
        self.s3.delete_object(Bucket=BUCKET, Key=attachment.file.name)
        self.client.force_login(self.agent)
        response = self.client.get(reverse("incident_attachment_download", args=[self.incident.pk, attachment.pk]))
        self.assertEqual(response.status_code, 404)

    def test_deleting_an_attachment_removes_the_object(self):
        attachment = self.upload()
        self.assertEqual(len(self.keys()), 1)
        with self.captureOnCommitCallbacks(execute=True):
            delete_attachment(attachment, actor=self.agent)
        self.assertEqual(self.keys(), [])
        self.assertFalse(IncidentAttachment.objects.filter(pk=attachment.pk).exists())

    def test_storage_outage_during_delete_does_not_raise(self):
        attachment = self.upload()
        with patch("storages.backends.s3.S3Storage.delete", side_effect=RuntimeError("bucket unreachable")):
            with self.assertLogs("incidents.incidents", level="ERROR"):
                with self.captureOnCommitCallbacks(execute=True):
                    delete_attachment(attachment, actor=self.agent)
        self.assertFalse(IncidentAttachment.objects.filter(pk=attachment.pk).exists())

    def test_failed_upload_leaves_no_orphan_file(self):
        failing_audit = MagicMock()
        failing_audit.objects.create.side_effect = RuntimeError("database went away")
        with patch("incidents.incidents.AuditLog", failing_audit):
            with self.assertRaises(RuntimeError):
                self.upload()
        self.assertEqual(IncidentAttachment.objects.count(), 0)
        self.assertEqual(self.keys(), [])

    def test_same_filename_twice_never_overwrites(self):
        first, second = self.upload(), self.upload(body=b"second version")
        self.assertNotEqual(first.file.name, second.file.name)
        self.assertEqual(len(self.keys()), 2)
        with first.file.open("rb") as handle:
            self.assertEqual(handle.read(), b"ERROR: connection timeout\n")
