import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, SupportTeam, User
from .incidents import (
    add_comment,
    change_incident_status,
    close_incident,
    create_incident,
    reopen_incident,
    resolve_incident,
)
from .models import (
    EscalationEvent,
    EscalationRule,
    EscalationTrigger,
    Incident,
    IncidentAttachment,
    NotificationLog,
    NotificationStatus,
    Priority,
    Service,
    Status,
)
from .sla import apply_sla_policy, escalate_incident, evaluate_escalations, get_sla_status

TEMP_MEDIA = tempfile.mkdtemp(prefix="sd_test_media_")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class IncidentEnterpriseWorkflowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.team_a = SupportTeam.objects.get_or_create(name="Help Desk", defaults={"is_active": True})[0]
        self.team_b = SupportTeam.objects.get_or_create(name="Security Team", defaults={"is_active": True})[0]
        self.service_a = Service.objects.get_or_create(
            slug="test-endpoint",
            defaults={"name": "Test Endpoint", "default_support_team": self.team_a, "is_active": True},
        )[0]
        self.service_b = Service.objects.get_or_create(
            slug="test-secops",
            defaults={"name": "Test SecOps", "default_support_team": self.team_b, "is_active": True},
        )[0]

        self.reporter = User.objects.create_user(
            username="reporter", email="reporter@example.com", password="password", role=Role.END_USER
        )
        self.other_user = User.objects.create_user(
            username="otheruser", email="other@example.com", password="password", role=Role.END_USER
        )
        self.agent_a1 = User.objects.create_user(
            username="agent_a1",
            email="agent_a1@example.com",
            password="password",
            role=Role.AGENT,
            support_team=self.team_a,
        )
        self.agent_a2 = User.objects.create_user(
            username="agent_a2",
            email="agent_a2@example.com",
            password="password",
            role=Role.AGENT,
            support_team=self.team_a,
        )
        self.lead_a = User.objects.create_user(
            username="lead_a",
            email="lead_a@example.com",
            password="password",
            role=Role.TEAM_LEAD,
            support_team=self.team_a,
        )
        self.agent_b = User.objects.create_user(
            username="agent_b",
            email="agent_b@example.com",
            password="password",
            role=Role.AGENT,
            support_team=self.team_b,
        )
        self.admin = User.objects.create_user(
            username="admin_user",
            email="admin@example.com",
            password="password",
            role=Role.ADMIN,
        )

    def test_end_user_sees_only_own_incidents_and_cannot_open_others(self):
        own = Incident.objects.create(title="Own issue", description="Mine", reporter=self.reporter)
        other = Incident.objects.create(title="Secret issue", description="Not mine", reporter=self.other_user)

        self.client.force_login(self.reporter)
        list_resp = self.client.get(reverse("incident_list"))
        self.assertContains(list_resp, own.ticket_key)
        self.assertNotContains(list_resp, "Secret issue")

        detail_resp = self.client.get(reverse("incident_detail", args=[other.pk]))
        self.assertEqual(detail_resp.status_code, 404)

    def test_team_and_assignment_permission_isolation(self):
        inc_a1 = Incident.objects.create(
            title="Team A Ticket 1",
            description="Assigned to A1",
            reporter=self.reporter,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        inc_b = Incident.objects.create(
            title="Team B Ticket",
            description="Security incident",
            reporter=self.other_user,
            support_team=self.team_b,
            assignee=self.agent_b,
        )

        # Agent A2 cannot view Team B incident
        self.client.force_login(self.agent_a2)
        self.assertEqual(self.client.get(reverse("incident_detail", args=[inc_b.pk])).status_code, 404)

        # Agent A2 cannot mutate Agent A1's assigned incident
        resp = self.client.post(
            reverse("incident_status_update", args=[inc_a1.pk]),
            {"status": Status.IN_PROGRESS},
        )
        inc_a1.refresh_from_db()
        self.assertRedirects(resp, reverse("incident_detail", args=[inc_a1.pk]))
        self.assertEqual(inc_a1.status, Status.NEW)

        # Team Lead A cannot view Team B incident, but CAN reassign Team A ticket from A1 -> A2
        self.client.force_login(self.lead_a)
        self.assertEqual(self.client.get(reverse("incident_detail", args=[inc_b.pk])).status_code, 404)
        reassign_resp = self.client.post(
            reverse("incident_assign", args=[inc_a1.pk]),
            {"support_team": self.team_a.pk, "assignee": self.agent_a2.pk},
        )
        inc_a1.refresh_from_db()
        self.assertRedirects(reassign_resp, reverse("incident_detail", args=[inc_a1.pk]))
        self.assertEqual(inc_a1.assignee, self.agent_a2)
        self.assertEqual(inc_a1.status, Status.TRIAGED)

        # Admin can access and manage Team B incident
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("incident_detail", args=[inc_b.pk])).status_code, 200)

    def test_auto_routing_and_least_loaded_agent_assignment(self):
        # Give agent_a1 two open tickets so agent_a2 is least loaded
        Incident.objects.create(title="Load 1", description="d", reporter=self.reporter, support_team=self.team_a, assignee=self.agent_a1)
        Incident.objects.create(title="Load 2", description="d", reporter=self.reporter, support_team=self.team_a, assignee=self.agent_a1)

        with self.captureOnCommitCallbacks(execute=True):
            incident = create_incident(
                reporter=self.reporter,
                title="Keyboard broken",
                description="Space bar stuck",
                priority=Priority.MEDIUM,
                service=self.service_a,
            )

        self.assertTrue(incident.ticket_key.startswith("INC-"))
        self.assertEqual(incident.support_team, self.team_a)
        self.assertEqual(incident.assignee, self.agent_a2)
        self.assertIsNotNone(incident.assigned_at)
        self.assertIsNotNone(incident.response_due_at)
        self.assertIsNotNone(incident.resolution_due_at)
        self.assertTrue(incident.audit_logs.filter(field_name="support_team").exists())
        self.assertTrue(incident.audit_logs.filter(field_name="assignee").exists())

    def test_status_transition_guards_resolution_closure_and_reopen(self):
        incident = Incident.objects.create(
            title="VPN outage",
            description="Cannot connect",
            reporter=self.reporter,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )

        # Cannot close from NEW
        with self.assertRaises(ValidationError):
            change_incident_status(incident, Status.CLOSED, actor=self.agent_a1)
        with self.assertRaises(ValidationError):
            close_incident(incident, actor=self.agent_a1)

        # Cannot resolve directly from NEW
        with self.assertRaises(ValidationError):
            resolve_incident(incident, resolution_note="Fixed", actor=self.agent_a1)

        # Move to TRIAGED -> IN_PROGRESS (auto-acknowledges!)
        change_incident_status(incident, Status.TRIAGED, actor=self.agent_a1)
        self.assertIsNotNone(incident.acknowledged_at)
        change_incident_status(incident, Status.IN_PROGRESS, actor=self.agent_a1)

        # Cannot resolve without note
        with self.assertRaises(ValidationError):
            resolve_incident(incident, resolution_note="   ", actor=self.agent_a1)
        with self.assertRaises(ValidationError):
            change_incident_status(incident, Status.RESOLVED, actor=self.agent_a1)

        # Resolve with note
        resolve_incident(incident, resolution_note="Reset gateway tunnel.", actor=self.agent_a1)
        self.assertEqual(incident.status, Status.RESOLVED)
        self.assertIsNotNone(incident.resolved_at)

        # Close resolved incident
        close_incident(incident, actor=self.agent_a1)
        self.assertEqual(incident.status, Status.CLOSED)
        self.assertIsNotNone(incident.closed_at)

        # Reopen closed incident with reason
        with self.assertRaises(ValidationError):
            reopen_incident(incident, reason="  ", actor=self.lead_a)
        reopen_incident(incident, reason="User still experiencing disconnects.", actor=self.lead_a)
        self.assertEqual(incident.status, Status.IN_PROGRESS)
        self.assertEqual(incident.reopen_count, 1)
        self.assertIsNone(incident.closed_at)
        self.assertIsNotNone(incident.reopened_at)

    def test_end_user_cannot_resolve_close_or_view_internal_notes(self):
        incident = Incident.objects.create(
            title="Printer offline",
            description="No power",
            reporter=self.reporter,
            status=Status.RESOLVED,
            resolution_note="Replaced cable",
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        self.client.force_login(self.agent_a1)
        self.client.post(
            reverse("incident_comment", args=[incident.pk]),
            {"body": "SUPER SECRET INTERNAL NOTE", "is_internal": "on"},
        )

        self.client.force_login(self.reporter)
        detail = self.client.get(reverse("incident_detail", args=[incident.pk]))
        self.assertNotContains(detail, "SUPER SECRET INTERNAL NOTE")

        # End user cannot force internal comment
        self.client.post(
            reverse("incident_comment", args=[incident.pk]),
            {"body": "Public user reply", "is_internal": "on"},
        )
        self.assertFalse(incident.comments.filter(body="Public user reply", is_internal=True).exists())
        self.assertTrue(incident.comments.filter(body="Public user reply", is_internal=False).exists())

        # End user cannot resolve or close
        self.client.post(reverse("incident_resolve", args=[incident.pk]), {"resolution_note": "hijack"})
        self.client.post(reverse("incident_close", args=[incident.pk]))
        incident.refresh_from_db()
        self.assertEqual(incident.status, Status.RESOLVED)

    def test_attachments_validation_permissions_and_internal_hiding(self):
        incident = Incident.objects.create(
            title="Attachment test",
            description="See files",
            reporter=self.reporter,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        self.client.force_login(self.agent_a1)

        # Reject dangerous file extensions (including SVG)
        bad_svg = SimpleUploadedFile("xss.svg", b"<svg onload=alert(1)></svg>", content_type="image/svg+xml")
        self.client.post(reverse("incident_attachment_upload", args=[incident.pk]), {"file": bad_svg})
        self.assertEqual(incident.attachments.count(), 0)

        # Reject spoofed PNG magic bytes
        fake_png = SimpleUploadedFile("fake.png", b"not actually a png", content_type="image/png")
        self.client.post(reverse("incident_attachment_upload", args=[incident.pk]), {"file": fake_png})
        self.assertEqual(incident.attachments.count(), 0)

        # Reject oversized file (>5 MB)
        big_txt = SimpleUploadedFile("huge.txt", b"x" * (5 * 1024 * 1024 + 10), content_type="text/plain")
        self.client.post(reverse("incident_attachment_upload", args=[incident.pk]), {"file": big_txt})
        self.assertEqual(incident.attachments.count(), 0)

        # Upload valid public attachment and internal attachment (follow redirect to consume staff flash messages)
        good_txt = SimpleUploadedFile("error.log", b"ERROR: connection timeout\n", content_type="text/plain")
        self.client.post(reverse("incident_attachment_upload", args=[incident.pk]), {"file": good_txt}, follow=True)
        internal_pdf = SimpleUploadedFile("diag.pdf", b"%PDF-1.4\nfake", content_type="application/pdf")
        self.client.post(
            reverse("incident_attachment_upload", args=[incident.pk]),
            {"file": internal_pdf, "is_internal": "on"},
            follow=True,
        )
        self.assertEqual(incident.attachments.count(), 2)
        self.client.logout()

        pub_att = incident.attachments.get(is_internal=False)
        int_att = incident.attachments.get(is_internal=True)

        # Reporter can download public attachment with nosniff + attachment disposition
        self.client.force_login(self.reporter)
        dl_resp = self.client.get(reverse("incident_attachment_download", args=[incident.pk, pub_att.pk]))
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment", dl_resp["Content-Disposition"])
        # Read to the end rather than calling close(), which would also close the test DB connection.
        self.assertEqual(b"".join(dl_resp.streaming_content), b"ERROR: connection timeout\n")

        # Reporter is forbidden from downloading internal attachment
        int_dl = self.client.get(reverse("incident_attachment_download", args=[incident.pk, int_att.pk]))
        self.assertEqual(int_dl.status_code, 403)

        # Detail view hides internal attachment from reporter
        detail = self.client.get(reverse("incident_detail", args=[incident.pk]))
        self.assertContains(detail, "error.log")
        self.assertNotContains(detail, "diag.pdf")

        # Team B agent cannot download Team A attachment
        self.client.force_login(self.agent_b)
        self.assertEqual(
            self.client.get(reverse("incident_attachment_download", args=[incident.pk, pub_att.pk])).status_code,
            404,
        )

    def test_notifications_sent_for_lifecycle_and_internal_comments_exclude_reporter(self):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            incident = create_incident(
                reporter=self.reporter,
                title="Mail outage",
                description="Bounce backs",
                priority=Priority.HIGH,
                service=self.service_a,
                assignee=self.agent_a1,
            )
        self.assertTrue(NotificationLog.objects.filter(incident=incident, event_type="CREATED", status=NotificationStatus.SENT).exists())

        mail.outbox.clear()
        self.client.force_login(self.agent_a1)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("incident_comment", args=[incident.pk]),
                {"body": "Internal root cause note", "is_internal": "on"},
            )
        internal_recipients = [addr for msg in mail.outbox for addr in msg.to]
        self.assertNotIn(self.reporter.email, internal_recipients)
        self.assertIn(self.lead_a.email, internal_recipients)

        # Move ticket to IN_PROGRESS before resolving (per lifecycle rule)
        self.client.post(
            reverse("incident_status_update", args=[incident.pk]),
            {"status": Status.IN_PROGRESS},
        )
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("incident_resolve", args=[incident.pk]),
                {"resolution_note": "Cleared stuck SMTP queue."},
            )
        resolve_recipients = [addr for msg in mail.outbox for addr in msg.to]
        self.assertIn(self.reporter.email, resolve_recipients)

        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("incident_close", args=[incident.pk]))
        close_recipients = [addr for msg in mail.outbox for addr in msg.to]
        self.assertIn(self.reporter.email, close_recipients)

    def test_notification_failure_is_logged_and_does_not_crash_workflow(self):
        incident = Incident.objects.create(
            title="SMTP down test",
            description="desc",
            reporter=self.reporter,
            status=Status.IN_PROGRESS,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=RuntimeError("SMTP offline")):
            with self.captureOnCommitCallbacks(execute=True):
                resolve_incident(incident, resolution_note="Fixed anyway.", actor=self.agent_a1)
        incident.refresh_from_db()
        self.assertEqual(incident.status, Status.RESOLVED)
        self.assertTrue(
            NotificationLog.objects.filter(incident=incident, status=NotificationStatus.FAILED).exists()
        )

    def test_sla_breach_detection_and_idempotent_escalation_rules(self):
        now = timezone.now()
        old_created = now - timedelta(hours=10)
        incident = Incident.objects.create(
            title="Overdue critical incident",
            description="Production down",
            priority=Priority.CRITICAL,
            reporter=self.reporter,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        Incident.objects.filter(pk=incident.pk).update(
            created_at=old_created,
            response_due_at=old_created + timedelta(minutes=15),
            resolution_due_at=old_created + timedelta(hours=4),
        )
        incident.refresh_from_db()

        sla_info = get_sla_status(incident, now=now)
        self.assertEqual(sla_info["state"], "BREACHED")

        EscalationRule.objects.get_or_create(
            name="Test Critical Breach Rule",
            defaults={
                "priority": Priority.CRITICAL,
                "trigger_type": EscalationTrigger.RESPONSE_BREACH,
                "threshold_minutes": 0,
                "escalate_to_team_lead": True,
                "escalate_to_admins": True,
                "notify_assignee": True,
                "is_active": True,
            },
        )

        with self.captureOnCommitCallbacks(execute=True):
            first_run = evaluate_escalations(now=now)
        self.assertGreaterEqual(first_run["escalations_triggered"], 1)
        incident.refresh_from_db()
        self.assertTrue(incident.sla_response_breached)
        self.assertTrue(incident.sla_resolution_breached)
        self.assertGreaterEqual(incident.escalation_level, 1)

        count_after_first = EscalationEvent.objects.filter(incident=incident).count()
        # Running again must be idempotent for the same rules
        evaluate_escalations(now=now)
        self.assertEqual(EscalationEvent.objects.filter(incident=incident).count(), count_after_first)

        # Manual escalation with priority bump
        low_inc = Incident.objects.create(
            title="Manual esc",
            description="Needs urgent eyes",
            priority=Priority.MEDIUM,
            reporter=self.reporter,
            support_team=self.team_a,
            assignee=self.agent_a1,
        )
        with self.captureOnCommitCallbacks(execute=True):
            escalate_incident(low_inc, reason="Executive impact", actor=self.lead_a, bump_priority=True)
        low_inc.refresh_from_db()
        self.assertEqual(low_inc.priority, Priority.HIGH)
        self.assertEqual(low_inc.escalation_level, 1)

    def test_dashboard_metrics_search_filter_sort_pagination_and_performance_views(self):
        for i in range(18):
            Incident.objects.create(
                title=f"Bulk ticket {i}",
                description="Load test item",
                priority=Priority.HIGH if i % 3 == 0 else Priority.LOW,
                service=self.service_a,
                reporter=self.reporter,
                support_team=self.team_a,
                assignee=self.agent_a1 if i % 2 == 0 else self.agent_a2,
            )

        self.client.force_login(self.lead_a)

        # Pagination: 15 per page
        page1 = self.client.get(reverse("incident_list"))
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(page1.context["total_count"], 18)
        self.assertEqual(len(page1.context["incidents"]), 15)

        page2 = self.client.get(reverse("incident_list"), {"page": 2})
        self.assertEqual(len(page2.context["incidents"]), 3)

        # Search + filter + invalid sort fallback
        filtered = self.client.get(
            reverse("incident_list"),
            {"search": "Bulk ticket 0", "priority": Priority.HIGH, "sort": "DROP TABLE"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.context["page_obj"].paginator.count, 1)
        self.assertEqual(filtered.context["selected_sort"], "newest")

        # Performance & Teams dashboards accessible to staff
        perf = self.client.get(reverse("performance_dashboard"), {"days": "30"})
        self.assertEqual(perf.status_code, 200)
        self.assertEqual(perf.context["summary"]["total_count"], 18)
        self.assertContains(perf, "Test Endpoint")

        teams_resp = self.client.get(reverse("team_workload"))
        self.assertEqual(teams_resp.status_code, 200)
        self.assertContains(teams_resp, "agent_a1")

        # End user blocked from performance & teams dashboards
        self.client.force_login(self.reporter)
        self.assertRedirects(self.client.get(reverse("performance_dashboard")), reverse("incident_list"))
        self.assertRedirects(self.client.get(reverse("team_workload")), reverse("incident_list"))


class LifecycleAndSlaRegressionTests(TestCase):
    def setUp(self):
        self.team = SupportTeam.objects.get_or_create(name="Help Desk")[0]
        self.reporter = User.objects.create_user("rep", "rep@example.com", "password")
        self.agent = User.objects.create_user(
            "agent", "agent@example.com", "password", role=Role.AGENT, support_team=self.team
        )
        self.start = timezone.now()

    def at(self, **delta):
        """Run the block with the clock moved forward from the start of the test."""
        return patch("django.utils.timezone.now", return_value=self.start + timedelta(**delta))

    def make(self, status=Status.IN_PROGRESS, priority=Priority.MEDIUM):
        with self.at():
            incident = create_incident(
                reporter=self.reporter, title="t", description="d", priority=priority, assignee=self.agent
            )
            if status != Status.NEW:
                change_incident_status(incident, Status.IN_PROGRESS, actor=self.agent)
            if status == Status.PENDING_USER:
                change_incident_status(incident, status, actor=self.agent)
            if status == Status.RESOLVED:
                resolve_incident(incident, resolution_note="Fixed", actor=self.agent)
        return incident

    def post(self, incident, action, **data):
        self.client.force_login(self.agent)
        self.client.post(reverse(f"incident_{action}", args=[incident.pk]), data)
        incident.refresh_from_db()

    # 1. Status endpoint must not bypass resolve / close / reopen

    def test_status_endpoint_cannot_close_or_reopen(self):
        incident = self.make(Status.RESOLVED)
        for target in (Status.CLOSED, Status.IN_PROGRESS):
            self.post(incident, "status_update", status=target)
            self.assertEqual(incident.status, Status.RESOLVED)
        page = self.client.get(reverse("incident_detail", args=[incident.pk]))
        self.assertNotContains(page, reverse("incident_status_update", args=[incident.pk]))

    def test_status_endpoint_cannot_reuse_old_note_to_resolve(self):
        incident = self.make(Status.RESOLVED)
        reopen_incident(incident, reason="Still broken", actor=self.agent)
        self.post(incident, "status_update", status=Status.RESOLVED)
        self.assertEqual(incident.status, Status.IN_PROGRESS)

    # 2. Priority changes must move the deadline

    def test_priority_edit_recalculates_deadlines(self):
        incident = self.make(Status.NEW, Priority.LOW)
        self.post(incident, "edit", title="t", description="d", priority=Priority.CRITICAL)
        self.assertEqual(incident.response_due_at, incident.created_at + timedelta(minutes=15))
        self.assertEqual(incident.resolution_due_at, incident.created_at + timedelta(hours=4))

    def test_priority_bump_recalculates_resolution_but_not_judged_response(self):
        incident = self.make(priority=Priority.HIGH)
        response_due = incident.response_due_at
        escalate_incident(incident, reason="Exec impact", actor=self.agent, bump_priority=True)
        incident.refresh_from_db()
        self.assertEqual(incident.priority, Priority.CRITICAL)
        self.assertEqual(incident.resolution_due_at, incident.created_at + timedelta(hours=4))
        self.assertEqual(incident.response_due_at, response_due)

    # 3. The resolution clock pauses while waiting on the user

    def test_pending_user_pauses_clock_everywhere(self):
        incident = self.make(Status.PENDING_USER)
        later = self.start + timedelta(days=3)
        self.assertEqual(get_sla_status(incident, now=later)["state"], "ON_TRACK")
        evaluate_escalations(now=later)
        incident.refresh_from_db()
        self.assertFalse(incident.sla_resolution_breached)
        self.assertEqual(incident.escalation_level, 0)

        Incident.objects.filter(pk=incident.pk).update(
            created_at=self.start - timedelta(days=3),
            sla_paused_at=self.start - timedelta(days=3),
            resolution_due_at=self.start - timedelta(days=2),
        )
        self.client.force_login(self.agent)
        page = self.client.get(reverse("incident_list"), {"sla": "breached"})
        self.assertEqual(page.context["page_obj"].paginator.count, 0)
        self.assertEqual(page.context["summary"]["breached_active"], 0)

    def test_ticket_already_overdue_when_paused_stays_breached(self):
        incident = self.make()
        with self.at(days=2):
            change_incident_status(incident, Status.PENDING_USER, actor=self.agent)
        self.assertEqual(get_sla_status(incident, now=self.start + timedelta(days=5))["state"], "BREACHED")

    def test_reporter_reply_resumes_work_and_extends_deadline(self):
        incident = self.make(Status.PENDING_USER)
        due = incident.resolution_due_at
        add_comment(incident, author=self.agent, body="Any news?")
        self.assertEqual(incident.status, Status.PENDING_USER)
        with self.at(days=3):
            add_comment(incident, author=self.reporter, body="Here you go")
        incident.refresh_from_db()
        self.assertEqual(incident.status, Status.IN_PROGRESS)
        self.assertIsNone(incident.sla_paused_at)
        self.assertEqual(incident.resolution_due_at, due + timedelta(days=3))
        # Paused time survives a later recalculation from priority.
        apply_sla_policy(incident)
        self.assertEqual(incident.resolution_due_at, due + timedelta(days=3))

    def test_resolving_while_pending_excludes_paused_time(self):
        incident = self.make(Status.PENDING_USER)
        with self.at(days=3):
            resolve_incident(incident, resolution_note="Done", actor=self.agent)
        incident.refresh_from_db()
        self.assertFalse(incident.sla_resolution_breached)
        self.assertEqual(get_sla_status(incident)["state"], "MET")

    # 4. Reopening resumes the clock instead of breaching

    def test_reopen_resumes_with_remaining_time(self):
        incident = self.make()
        due = incident.resolution_due_at
        with self.at(hours=1):
            resolve_incident(incident, resolution_note="Fixed", actor=self.agent)
        with self.at(days=10):
            reopen_incident(incident, reason="Back again", actor=self.agent)
            self.assertEqual(get_sla_status(incident)["state"], "ON_TRACK")
        incident.refresh_from_db()
        self.assertEqual(incident.resolution_due_at, due + timedelta(days=10, hours=-1))

    # 5. Stale copies must not overwrite newer changes

    def test_stale_status_change_does_not_undo_resolution(self):
        incident = self.make()
        stale = Incident.objects.get(pk=incident.pk)
        resolve_incident(incident, resolution_note="Fixed", actor=self.agent)
        with self.assertRaises(ValidationError):
            change_incident_status(stale, Status.PENDING_USER, actor=self.agent)
        incident.refresh_from_db()
        self.assertEqual(incident.status, Status.RESOLVED)

    def test_stale_escalations_both_count(self):
        incident = self.make()
        stale = Incident.objects.get(pk=incident.pk)
        escalate_incident(incident, reason="one", actor=self.agent)
        escalate_incident(stale, reason="two", actor=self.agent)
        incident.refresh_from_db()
        self.assertEqual(incident.escalation_level, 2)

    # 6. Auto-assignment respects capacity

    def test_auto_assignment_stops_at_agent_limit(self):
        self.agent.max_active_tickets = 1
        self.agent.save()
        tickets = [create_incident(reporter=self.reporter, title="t", description="d") for _ in range(2)]
        self.assertEqual([t.assignee for t in tickets], [self.agent, None])
        self.assertEqual(tickets[1].support_team, self.team)
