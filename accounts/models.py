from django.contrib.auth.models import AbstractUser
from django.db import models


class Role(models.TextChoices):
    END_USER = "END_USER", "End user"
    AGENT = "AGENT", "Agent"
    TEAM_LEAD = "TEAM_LEAD", "Team lead"
    ADMIN = "ADMIN", "Admin"


class SupportTeam(models.Model):
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class User(AbstractUser):
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.END_USER,
    )
    support_team = models.ForeignKey(
        SupportTeam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="members",
    )

    def save(self, *args, **kwargs):
        self.is_staff = self.role == Role.ADMIN
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


