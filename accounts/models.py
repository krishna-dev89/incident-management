from django.db import models
from django.contrib.auth.models import AbstractUser

STATUS_CHOICES=[
    ('END_USER','enduser'),
    ('AGENT','Agent'),
    ('TEAM_LEAD','team lead'),
    ('ADMIN','admin'),
]

class User(AbstractUser):
    roles=models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='END_USER'
    )
    support_team=models.ForeignKey(
        SupportTeam,
        on_delete=models.SET_NULL,
        NULL=True,
        blank=True,
        related_names="members",
    )
    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"
    

class SupportTeam(models.Model):
    name=models.CharField(max_length=200)
    description=models.TextField(blank=True)
    is_active=models.BooleanField(default=True)
    def __str__(self):
        return self.name
    

