from django.db import models
from django.db import models
from accounts.models import SupportTeam
from django.conf import settings


# Create your models here.
class Status(models.TextChoices):
    NEW="NEW","new"
    TRIAGED="TRIAGED","triaged"
    IN_PROGESS="IN_PROGRESS","in progress"
    PENDING_USER="PENDING_USER","pending user"
    RESOLVED="RESOLVED","resolved"
    CLOSED="CLOSED","closed"

class Priority(models.TextChoices):
    LOW="LOW","low"
    MEDIUM="MEDIUM","medium"
    HIGH="HIGH","High"
    CRITICAL="CRITICAL","critical"




class Incident(models.Model):
    id=models.CharField(unique=True, blank=True,max_length=20)
    title=models.CharField(max_length=200,blank=False)
    description=models.TextField(blank=False)
    status_choices=models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    priority_choices=models.CharField(
        max_length=20,
        choices=Priority.choices,
        default=Priority.MEDIUM,)
    reporter=models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        NULL=True,
        blank=True,
        related_name="assigned_incidents",
    )
    assignee=models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        NULL=True,
        blank=True,
        related_name="assigned_incidents",
    )
    support_team=models.ForeignKey(
        SupportTeam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incidents"

    )

    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
     label=self.id or f"INC--{self.pk}"
     return f"{label}:{self.title}"
    
class IncidentComment(models.Model):
     is_internal=models.BooleanField(default=False)
     author=models.ForeignKey(
         settings.AUTH_USER_MODEL,
         on_delete=models.PROTECT,
         created_at=models.DateTimeField(auto_now_add=True)
        )
     body=models.TextField()
     created_at=models.DateTimeField(auto_now_add=True)
     class Meta:
         ordering=["created_at"]
     def __str__(self):
        visibility = "Internal" if self.is_internal else "Public"
        return f"[{visibility}] {self.incident} by {self.author}"    

class AuditLog(models.Model):
    incident=models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="audit_logs"
    )
    actor=models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs"
    )
    old_value=models.CharField(blank=True)
    new_value=models.CharField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    field_name = models.CharField(max_length=100, blank=True)
    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        actor_name = self.actor.username if self.actor else "System"
        return f"{self.incident}: {self.field_name} ({self.old_value} -> {self.new_value}) by {actor_name}"
    
