from django.test import TestCase
from django.urls import reverse

from accounts.models import Role, SupportTeam, User
from .models import Incident, Status


class IncidentWorkflowTests(TestCase):
    def setUp(self):
        self.reporter = User.objects.create_user(username="reporter", password="password")
        self.agent = User.objects.create_user(username="agent", password="password", role=Role.AGENT)

    def test_end_user_sees_only_own_incidents(self):
        own = Incident.objects.create(title="Own", description="Own issue", reporter=self.reporter)
        Incident.objects.create(title="Other", description="Other issue", reporter=self.agent)

        self.client.force_login(self.reporter)
        response = self.client.get(reverse("incident_list"))

        self.assertContains(response, own.ticket_key)
        self.assertNotContains(response, "Other")

    def test_create_incident_generates_ticket_key(self):
        self.client.force_login(self.reporter)
        response = self.client.post(reverse("incident_create"), {
            "title": "Printer problem",
            "description": "The printer is offline",
            "priority": "MEDIUM",
        })

        incident = Incident.objects.get(title="Printer problem")
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertTrue(incident.ticket_key.startswith("INC-"))
        self.assertEqual(incident.reporter, self.reporter)

    def test_agent_can_change_status(self):
        incident = Incident.objects.create(title="Ticket", description="Description", reporter=self.reporter)
        self.client.force_login(self.agent)

        response = self.client.post(reverse("incident_status_update", args=[incident.pk]), {
            "status": Status.TRIAGED,
        })

        incident.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.TRIAGED)

    def test_create_form_lists_active_support_team(self):
        team = SupportTeam.objects.create(name="Network Team", is_active=True)
        SupportTeam.objects.create(name="Inactive Team", is_active=False)
        self.client.force_login(self.reporter)

        response = self.client.get(reverse("incident_create"))

        self.assertContains(response, team.name)
        self.assertNotContains(response, "Inactive Team")

    def test_team_lead_sees_all_incidents_and_can_manage_them(self):
        own = Incident.objects.create(title="User ticket", description="Own issue", reporter=self.reporter)
        Incident.objects.create(title="Another ticket", description="Another issue", reporter=self.agent)
        team_lead = User.objects.create_user(username="lead", password="password", role=Role.TEAM_LEAD)
        self.client.force_login(team_lead)

        response = self.client.get(reverse("incident_list"))
        self.assertContains(response, "User ticket")
        self.assertContains(response, "Another ticket")

        response = self.client.post(reverse("incident_status_update", args=[own.pk]), {"status": Status.TRIAGED})
        own.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[own.pk]))
        self.assertEqual(own.status, Status.TRIAGED)

    def test_end_user_cannot_change_status_or_assign(self):
        incident = Incident.objects.create(title="Private ticket", description="Issue", reporter=self.reporter)
        self.client.force_login(self.reporter)

        status_response = self.client.post(reverse("incident_status_update", args=[incident.pk]), {"status": Status.CLOSED})
        assign_response = self.client.post(reverse("incident_assign", args=[incident.pk]), {"assignee": self.agent.pk})

        incident.refresh_from_db()
        self.assertRedirects(status_response, reverse("incident_detail", args=[incident.pk]))
        self.assertRedirects(assign_response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.NEW)
        self.assertIsNone(incident.assignee)

    def test_agent_assignment_and_comment_workflow(self):
        incident = Incident.objects.create(title="Assigned ticket", description="Issue", reporter=self.reporter)
        team = SupportTeam.objects.create(name="QA Help Desk", is_active=True)
        self.agent.support_team = team
        self.agent.save()
        self.client.force_login(self.agent)

        assign_response = self.client.post(reverse("incident_assign", args=[incident.pk]), {
            "assignee": self.agent.pk,
            "support_team": team.pk,
        })
        comment_response = self.client.post(reverse("incident_comment", args=[incident.pk]), {
            "body": "Investigating the issue.",
            "is_internal": "on",
        })

        incident.refresh_from_db()
        self.assertRedirects(assign_response, reverse("incident_detail", args=[incident.pk]))
        self.assertRedirects(comment_response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.TRIAGED)
        self.assertEqual(incident.assignee, self.agent)
        self.assertEqual(incident.support_team, team)
        self.assertEqual(incident.comments.filter(body="Investigating the issue.", is_internal=True).count(), 1)

    def test_end_user_cannot_create_duplicate_status_change_from_resolved(self):
        incident = Incident.objects.create(title="Closed flow", description="Issue", reporter=self.reporter, status=Status.RESOLVED)
        self.client.force_login(self.agent)

        response = self.client.post(reverse("incident_status_update", args=[incident.pk]), {"status": Status.NEW})

        incident.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.RESOLVED)

    def test_agent_can_resolve_incident_with_note(self):
        incident = Incident.objects.create(
            title="Printer issue",
            description="Printer is offline",
            reporter=self.reporter,
            status=Status.IN_PROGRESS,
        )
        self.client.force_login(self.agent)

        response = self.client.post(reverse("incident_resolve", args=[incident.pk]), {
            "resolution_note": "Restarted the print spooler and verified all test jobs.",
        })

        incident.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.RESOLVED)
        self.assertTrue(incident.resolution_note)
        self.assertIsNotNone(incident.resolved_at)

    def test_resolve_requires_resolution_note(self):
        incident = Incident.objects.create(
            title="Printer issue",
            description="Printer is offline",
            reporter=self.reporter,
            status=Status.IN_PROGRESS,
        )
        self.client.force_login(self.agent)

        response = self.client.post(reverse("incident_resolve", args=[incident.pk]), {
            "resolution_note": "   ",
        })

        incident.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.IN_PROGRESS)

    def test_agent_can_close_resolved_incident(self):
        incident = Incident.objects.create(
            title="Printer issue",
            description="Printer is offline",
            reporter=self.reporter,
            status=Status.RESOLVED,
            resolution_note="Printer spooler restarted.",
        )
        self.client.force_login(self.agent)

        response = self.client.post(reverse("incident_close", args=[incident.pk]))

        incident.refresh_from_db()
        self.assertRedirects(response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.CLOSED)
        self.assertIsNotNone(incident.closed_at)

    def test_end_user_cannot_resolve_or_close(self):
        incident = Incident.objects.create(
            title="Printer issue",
            description="Printer is offline",
            reporter=self.reporter,
            status=Status.RESOLVED,
            resolution_note="Fixed.",
        )
        self.client.force_login(self.reporter)

        resolve_response = self.client.post(reverse("incident_resolve", args=[incident.pk]), {
            "resolution_note": "User attempted resolution.",
        })
        close_response = self.client.post(reverse("incident_close", args=[incident.pk]))

        incident.refresh_from_db()
        self.assertRedirects(resolve_response, reverse("incident_detail", args=[incident.pk]))
        self.assertRedirects(close_response, reverse("incident_detail", args=[incident.pk]))
        self.assertEqual(incident.status, Status.RESOLVED)
