from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Role(models.TextChoices):
    END_USER = "END_USER", "End user"
    AGENT = "AGENT", "Agent"
    TEAM_LEAD = "TEAM_LEAD", "Team lead"
    ADMIN = "ADMIN", "Admin"


class SupportTeam(models.Model):
    name = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True)
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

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
    job_title = models.CharField(max_length=120, blank=True)
    max_active_tickets = models.PositiveSmallIntegerField(default=10)
    email_verified = models.BooleanField(default=True)
    # New address awaiting confirmation; `email` stays in use until then.
    pending_email = models.EmailField(blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.is_staff = self.role == Role.ADMIN
        if not self.is_active and self.email_verified and self.deactivated_at is None:
            self.deactivated_at = timezone.now()
        elif self.is_active and self.deactivated_at is not None:
            self.deactivated_at = None
        super().save(*args, **kwargs)

    @property
    def is_admin_role(self) -> bool:
        return self.is_active and self.role == Role.ADMIN

    @property
    def is_team_lead_role(self) -> bool:
        return self.is_active and self.role == Role.TEAM_LEAD

    @property
    def is_agent_role(self) -> bool:
        return self.is_active and self.role == Role.AGENT

    @property
    def is_service_desk_staff(self) -> bool:
        return self.is_active and self.role in {Role.AGENT, Role.TEAM_LEAD, Role.ADMIN}

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"
