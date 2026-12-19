import os
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from accounts.models import SupportTeam


class Status(models.TextChoices):
    NEW = "NEW", "New"
    TRIAGED = "TRIAGED", "Triaged"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    PENDING_USER = "PENDING_USER", "Pending user"
    RESOLVED = "RESOLVED", "Resolved"
    CLOSED = "CLOSED", "Closed"


class Priority(models.TextChoices):
    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"
    CRITICAL = "CRITICAL", "Critical"


DEFAULT_SLA_TARGETS = {
    Priority.CRITICAL: {"response": 15, "resolution": 240, "warning": 75},
    Priority.HIGH: {"response": 60, "resolution": 480, "warning": 75},
    Priority.MEDIUM: {"response": 240, "resolution": 1440, "warning": 75},
    Priority.LOW: {"response": 480, "resolution": 4320, "warning": 75},
}


class Service(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    default_support_team = models.ForeignKey(
        SupportTeam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="services",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SLAPolicy(models.Model):
    priority = models.CharField(
        max_length=20,
        choices=Priority.choices,
        unique=True,
    )
    response_time_minutes = models.PositiveIntegerField(
        help_text="Target acknowledgment time in minutes.",
    )
    resolution_time_minutes = models.PositiveIntegerField(
        help_text="Target resolution time in minutes.",
    )
    warning_threshold_percent = models.PositiveSmallIntegerField(
        default=75,
        help_text="Percentage of SLA window elapsed before marking At Risk.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "SLA Policy"
        verbose_name_plural = "SLA Policies"
        ordering = ["priority"]

    def __str__(self):
        return f"{self.get_priority_display()} SLA ({self.response_time_minutes}m / {self.resolution_time_minutes}m)"


class EscalationTrigger(models.TextChoices):
    AT_RISK = "AT_RISK", "Approaching SLA deadline"
    RESPONSE_BREACH = "RESPONSE_BREACH", "Response SLA breached"
    RESOLUTION_BREACH = "RESOLUTION_BREACH", "Resolution SLA breached"
    UNASSIGNED_MINUTES = "UNASSIGNED_MINUTES", "Unassigned too long"


class EscalationRule(models.Model):
    name = models.CharField(max_length=150, unique=True)
    priority = models.CharField(
        max_length=20,
        choices=Priority.choices,
        blank=True,
        help_text="Leave blank to apply to all priorities.",
    )
    trigger_type = models.CharField(
        max_length=30,
        choices=EscalationTrigger.choices,
    )
    threshold_minutes = models.PositiveIntegerField(
        default=0,
        help_text="Minutes past breach (or unassigned duration) before triggering.",
    )
    escalate_to_team_lead = models.BooleanField(default=True)
    escalate_to_admins = models.BooleanField(default=False)
    notify_assignee = models.BooleanField(default=True)
    bump_priority = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        scope = self.get_priority_display() if self.priority else "All priorities"
        return f"{self.name} ({scope} · {self.get_trigger_type_display()})"


class Incident(models.Model):
    ticket_key = models.CharField(max_length=20, unique=True, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.MEDIUM)
    service = models.ForeignKey(
        Service,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incidents",
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reported_incidents",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_incidents",
    )
    support_team = models.ForeignKey(
        SupportTeam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="incidents",
    )
    resolution_note = models.TextField(blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopen_count = models.PositiveIntegerField(default=0)
    response_due_at = models.DateTimeField(null=True, blank=True, db_index=True)
    resolution_due_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sla_response_breached = models.BooleanField(default=False)
    sla_resolution_breached = models.BooleanField(default=False)
    # Set while the resolution clock is stopped (status PENDING_USER).
    sla_paused_at = models.DateTimeField(null=True, blank=True)
    # Total time already excluded from the resolution clock.
    sla_paused_duration = models.DurationField(default=timedelta)
    escalation_level = models.PositiveSmallIntegerField(default=0)
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalation_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "priority"], name="inc_status_priority_idx"),
            models.Index(fields=["support_team", "status"], name="inc_team_status_idx"),
            models.Index(fields=["assignee", "status"], name="inc_assignee_status_idx"),
            models.Index(fields=["service", "status"], name="inc_service_status_idx"),
            models.Index(fields=["-created_at"], name="inc_created_desc_idx"),
        ]

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)

        update_fields = []
        if not self.ticket_key:
            self.ticket_key = f"INC-{self.pk:04d}"
            update_fields.append("ticket_key")

        if is_new and (self.response_due_at is None or self.resolution_due_at is None):
            base_time = self.created_at or timezone.now()
            defaults = DEFAULT_SLA_TARGETS.get(self.priority, DEFAULT_SLA_TARGETS[Priority.MEDIUM])
            policy = SLAPolicy.objects.filter(priority=self.priority, is_active=True).first()
            resp_mins = policy.response_time_minutes if policy else defaults["response"]
            res_mins = policy.resolution_time_minutes if policy else defaults["resolution"]
            if self.response_due_at is None:
                self.response_due_at = base_time + timedelta(minutes=resp_mins)
                update_fields.append("response_due_at")
            if self.resolution_due_at is None:
                self.resolution_due_at = base_time + timedelta(minutes=res_mins)
                update_fields.append("resolution_due_at")

        if update_fields:
            super().save(update_fields=update_fields)

    @property
    def is_open(self) -> bool:
        return self.status not in {Status.RESOLVED, Status.CLOSED}

    @property
    def acknowledgment_minutes(self):
        if self.acknowledged_at and self.created_at:
            delta = (self.acknowledged_at - self.created_at).total_seconds() / 60.0
            return max(0, round(delta, 1))
        return None

    @property
    def resolution_minutes(self):
        if self.resolved_at and self.created_at:
            delta = (self.resolved_at - self.created_at).total_seconds() / 60.0
            return max(0, round(delta, 1))
        return None

    def __str__(self):
        return f"{self.ticket_key or 'Draft'}: {self.title}"


class IncidentComment(models.Model):
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="comments",
    )
    is_internal = models.BooleanField(default=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="incident_comments",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        visibility = "Internal" if self.is_internal else "Public"
        return f"[{visibility}] {self.incident} by {self.author}"


def attachment_upload_path(instance, filename: str) -> str:
    _, ext = os.path.splitext(filename or "")
    safe_ext = ext.lower() if ext else ""
    token = uuid.uuid4().hex
    incident_id = instance.incident_id or "pending"
    return f"incidents/{incident_id}/{token}{safe_ext}"


class IncidentAttachment(models.Model):
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_attachments",
    )
    file = models.FileField(upload_to=attachment_upload_path, max_length=255)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, default="application/octet-stream")
    file_size = models.PositiveIntegerField(default=0)
    is_internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def file_size_display(self) -> str:
        size = self.file_size
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        return f"{size / (1024 * 1024):.2f} MB"

    def __str__(self):
        return f"{self.original_filename} ({self.incident.ticket_key})"


class AuditLog(models.Model):
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="audit_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs",
    )
    field_name = models.CharField(max_length=100, blank=True)
    old_value = models.CharField(max_length=255, blank=True)
    new_value = models.CharField(max_length=255, blank=True)
    is_internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"], name="audit_created_desc_idx"),
        ]

    def __str__(self):
        actor_name = self.actor.username if self.actor else "System"
        return f"{self.incident}: {self.field_name} ({self.old_value} -> {self.new_value}) by {actor_name}"


class EscalationEvent(models.Model):
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        related_name="escalation_events",
    )
    rule = models.ForeignKey(
        EscalationRule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="triggered_escalations",
    )
    trigger_type = models.CharField(max_length=30, default="MANUAL")
    reason = models.CharField(max_length=255)
    previous_priority = models.CharField(max_length=20, blank=True)
    new_priority = models.CharField(max_length=20, blank=True)
    escalation_level = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.incident.ticket_key} escalation L{self.escalation_level}: {self.reason}"


class NotificationStatus(models.TextChoices):
    SENT = "SENT", "Sent"
    FAILED = "FAILED", "Failed"


class NotificationLog(models.Model):
    incident = models.ForeignKey(
        Incident,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notification_logs",
    )
    event_type = models.CharField(max_length=40)
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=255)
    status = models.CharField(
        max_length=15,
        choices=NotificationStatus.choices,
        default=NotificationStatus.SENT,
    )
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event_type", "status"], name="notif_event_status_idx"),
        ]

    def __str__(self):
        return f"[{self.status}] {self.event_type} -> {self.recipient_email}"
