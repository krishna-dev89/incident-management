import re

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .models import Role, SupportTeam, User
from .tokens import account_activation_token


class AccountAuthAndSecurityTests(TestCase):
    def test_public_signup_creates_only_inactive_end_user_and_sends_activation(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "newuser",
                "first_name": "Alex",
                "last_name": "Rivera",
                "email": "newuser@example.com",
                "password1": "Strong-test-password-123!",
                "password2": "Strong-test-password-123!",
                # Attempt role escalation via form tampering
                "role": Role.ADMIN,
                "is_staff": "on",
                "is_superuser": "on",
            },
        )

        self.assertRedirects(response, reverse("activation_sent"))
        user = User.objects.get(username="newuser")
        self.assertEqual(user.role, Role.END_USER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_active)
        self.assertFalse(user.email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/activate/", mail.outbox[0].body)

        # Unverified user cannot log in
        login_resp = self.client.post(
            reverse("login"),
            {"username": "newuser", "password": "Strong-test-password-123!"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, "awaiting email activation")

        # Activate using emailed token
        match = re.search(r"/accounts/activate/[^/\s]+/[^/\s]+/", mail.outbox[0].body)
        self.assertIsNotNone(match)
        activate_resp = self.client.get(match.group(0))
        self.assertRedirects(activate_resp, reverse("login"))

        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.email_verified)
        self.assertIsNotNone(user.activated_at)

        # Token cannot be reused
        reuse_resp = self.client.get(match.group(0))
        self.assertEqual(reuse_resp.status_code, 400)

    @override_settings(REQUIRE_ACCOUNT_ACTIVATION=False)
    def test_signup_without_activation_logs_user_in_as_end_user(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "instantuser",
                "email": "instant@example.com",
                "password1": "Strong-test-password-123!",
                "password2": "Strong-test-password-123!",
            },
        )
        user = User.objects.get(username="instantuser")
        self.assertRedirects(response, reverse("incident_list"))
        self.assertEqual(user.role, Role.END_USER)
        self.assertTrue(user.is_active)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_admin_deactivated_account_cannot_login_or_reactivate_via_token(self):
        user = User.objects.create_user(
            username="suspended",
            email="suspended@example.com",
            password="Strong-test-password-123!",
            is_active=False,
            email_verified=True,
        )
        login_resp = self.client.post(
            reverse("login"),
            {"username": "suspended", "password": "Strong-test-password-123!"},
        )
        self.assertContains(login_resp, "deactivated")

        # Resend must NOT send activation email for admin-suspended account
        mail.outbox.clear()
        resend_resp = self.client.post(reverse("resend_activation"), {"email": "suspended@example.com"})
        self.assertRedirects(resend_resp, reverse("activation_sent"))
        self.assertEqual(len(mail.outbox), 0)

        # Even a freshly minted token must refuse to reactivate an already-verified account
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = account_activation_token.make_token(user)
        resp = self.client.get(reverse("activate_account", kwargs={"uidb64": uid, "token": token}))
        self.assertEqual(resp.status_code, 400)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_resend_activation_works_without_account_enumeration(self):
        User.objects.create_user(
            username="pending",
            email="pending@example.com",
            password="Strong-test-password-123!",
            is_active=False,
            email_verified=False,
        )
        resp_missing = self.client.post(reverse("resend_activation"), {"email": "missing@example.com"})
        resp_pending = self.client.post(reverse("resend_activation"), {"email": "pending@example.com"})
        self.assertRedirects(resp_missing, reverse("activation_sent"))
        self.assertRedirects(resp_pending, reverse("activation_sent"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["pending@example.com"])

    def test_deactivated_logged_in_user_is_immediately_logged_out(self):
        user = User.objects.create_user(username="active", password="password")
        self.client.force_login(user)

        user.is_active = False
        user.save()

        response = self.client.get(reverse("incident_list"))
        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_reset_flow_end_to_end(self):
        user = User.objects.create_user(
            username="resetme",
            email="resetme@example.com",
            password="Old-password-12345!",
        )
        resp = self.client.post(reverse("password_reset"), {"email": "resetme@example.com"})
        self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)

        match = re.search(r"/accounts/reset/[^/\s]+/[^/\s]+/", mail.outbox[0].body)
        self.assertIsNotNone(match)

        confirm_get = self.client.get(match.group(0), follow=True)
        self.assertEqual(confirm_get.status_code, 200)
        reset_post_url = confirm_get.request["PATH_INFO"]

        confirm_post = self.client.post(
            reset_post_url,
            {
                "new_password1": "New-strong-password-987!",
                "new_password2": "New-strong-password-987!",
            },
        )
        self.assertRedirects(confirm_post, reverse("password_reset_complete"))

        user.refresh_from_db()
        self.assertTrue(user.check_password("New-strong-password-987!"))

    def test_authenticated_user_cannot_open_signup(self):
        user = User.objects.create_user(username="existing", password="password")
        self.client.force_login(user)
        response = self.client.get(reverse("signup"))
        self.assertRedirects(response, reverse("incident_list"))

    def test_logout_redirects_to_sign_in_page(self):
        user = User.objects.create_user(username="existing", password="password")
        self.client.force_login(user)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_profile_update_persists(self):
        user = User.objects.create_user(username="worker", email="worker@example.com", password="password")
        self.client.force_login(user)
        resp = self.client.post(
            reverse("profile"),
            {
                "first_name": "Jordan",
                "last_name": "Lee",
                "email": "jordan.lee@example.com",
                "job_title": "Systems Engineer",
            },
        )
        self.assertRedirects(resp, reverse("profile"))
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Jordan")
        self.assertEqual(user.job_title, "Systems Engineer")

    def _change_email(self, user, email):
        self.client.force_login(user)
        self.client.post(
            reverse("profile"),
            {"first_name": "Jo", "last_name": "Lee", "email": email, "job_title": ""},
        )
        user.refresh_from_db()

    def _confirmation_link(self):
        return re.search(r"/accounts/email/confirm/\S+", mail.outbox[-1].body).group(0)

    def test_email_change_applies_only_after_confirmation(self):
        user = User.objects.create_user(username="worker", email="worker@example.com", password="password")
        self._change_email(user, "new@example.com")
        self.assertEqual(user.first_name, "Jo")
        self.assertEqual(user.email, "worker@example.com")
        self.assertEqual(user.pending_email, "new@example.com")
        self.assertEqual(mail.outbox[-1].to, ["new@example.com"])

        link = self._confirmation_link()
        self.assertRedirects(self.client.get(link), reverse("profile"))
        user.refresh_from_db()
        self.assertEqual(user.email, "new@example.com")
        self.assertEqual(user.pending_email, "")
        self.assertEqual(self.client.get(link).status_code, 400)

    def test_email_change_link_rejected_when_superseded_or_address_taken(self):
        user = User.objects.create_user(username="worker", email="worker@example.com", password="password")
        self._change_email(user, "first@example.com")
        old_link = self._confirmation_link()
        self._change_email(user, "second@example.com")
        self.assertEqual(self.client.get(old_link).status_code, 400)

        User.objects.create_user(username="rival", email="second@example.com", password="password")
        self.assertEqual(self.client.get(self._confirmation_link()).status_code, 400)
        user.refresh_from_db()
        self.assertEqual(user.email, "worker@example.com")

    @override_settings(REQUIRE_ACCOUNT_ACTIVATION=False)
    def test_email_change_is_immediate_when_verification_is_disabled(self):
        user = User.objects.create_user(username="worker", email="worker@example.com", password="password")
        self._change_email(user, "new@example.com")
        self.assertEqual(user.email, "new@example.com")

    def test_only_admin_role_can_access_admin_panel(self):
        team = SupportTeam.objects.create(name="Test Desk", is_active=True)
        admin_user = User.objects.create_user(
            username="deskadmin",
            password="password",
            role=Role.ADMIN,
        )
        self.assertTrue(admin_user.is_staff)
        self.client.force_login(admin_user)
        self.assertEqual(self.client.get("/admin/").status_code, 200)

        for username, role in [("normal", Role.END_USER), ("ag1", Role.AGENT), ("tl1", Role.TEAM_LEAD)]:
            u = User.objects.create_user(username=username, password="password", role=role, support_team=team)
            self.assertFalse(u.is_staff)
            self.client.force_login(u)
            self.assertEqual(self.client.get("/admin/").status_code, 302)

        superuser_wrong_role = User.objects.create_superuser(
            username="wrongrole",
            email="wrong@example.com",
            password="password",
            role=Role.END_USER,
        )
        self.assertFalse(superuser_wrong_role.is_staff)
        self.client.force_login(superuser_wrong_role)
        self.assertEqual(self.client.get("/admin/").status_code, 302)

    def test_healthz_endpoint_reports_database_ok(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})
