from django.test import TestCase
from django.urls import reverse

from .models import Role, User


class SignUpTests(TestCase):
    def test_signup_creates_end_user_and_logs_them_in(self):
        response = self.client.post(reverse("signup"), {
            "username": "newuser",
            "email": "newuser@example.com",
            "password1": "Strong-test-password-123",
            "password2": "Strong-test-password-123",
        })

        user = User.objects.get(username="newuser")
        self.assertRedirects(response, reverse("incident_list"))
        self.assertEqual(user.role, Role.END_USER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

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

    def test_only_admin_role_can_access_admin_panel(self):
        admin_user = User.objects.create_user(
            username="deskadmin",
            password="password",
            role=Role.ADMIN,
        )
        self.assertTrue(admin_user.is_staff)
        self.client.force_login(admin_user)
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 200)

        end_user = User.objects.create_user(username="normal", password="password")
        self.client.force_login(end_user)
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)

        superuser_wrong_role = User.objects.create_superuser(
            username="wrongrole",
            email="wrong@example.com",
            password="password",
            role=Role.END_USER,
        )
        self.assertFalse(superuser_wrong_role.is_staff)
        self.client.force_login(superuser_wrong_role)
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
