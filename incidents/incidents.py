from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import AuditLog, Incident, IncidentComment, Priority, Status

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    Status.NEW: {Status.TRIAGED, Status.IN_PROGRESS, Status.CLOSED},
    Status.TRIAGED: {Status.IN_PROGRESS, Status.PENDING_USER, Status.RESOLVED},
    Status.IN_PROGRESS: {Status.PENDING_USER, Status.RESOLVED},
    Status.PENDING_USER: {Status.IN_PROGRESS, Status.RESOLVED},
    Status.RESOLVED: {Status.CLOSED, Status.IN_PROGRESS},
    Status.CLOSED: set(),
}


def create_incident(
    *,
    reporter,
    title: str,
    description: str,
    priority: str = Priority.MEDIUM,
    support_team=None,
) -> Incident:
    if priority not in Priority.values:
        raise ValidationError(f"Invalid priority: {priority}")

    with transaction.atomic():
        incident = Incident.objects.create(
            reporter=reporter,
            title=title,
            description=description,
            priority=priority,
            support_team=support_team,
        )
        incident.ticket_key = f"INC-{incident.pk:04d}"
        incident.save(update_fields=["ticket_key"])

        AuditLog.objects.create(
            incident=incident,
            actor=reporter,
            field_name="status",
            old_value="",
            new_value=incident.status,
        )

    return incident


def change_incident_status(
    incident: Incident,
    new_status: str,
    actor=None,
) -> Incident:
    if new_status not in Status.values:
        raise ValidationError(f"Invalid status: {new_status}")

    old_status = incident.status
    if old_status == new_status:
        return incident

    allowed_next = ALLOWED_TRANSITIONS.get(old_status, set())
    if new_status not in allowed_next:
        raise ValidationError(
            f"Cannot transition incident from {old_status} to {new_status}."
        )

    with transaction.atomic():
        incident.status = new_status
        incident.save(update_fields=["status", "updated_at"])
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="status",
            old_value=old_status,
            new_value=new_status,
        )

    return incident


def resolve_incident(
    incident: Incident,
    *,
    resolution_note: str,
    actor=None,
) -> Incident:
    cleaned_note = resolution_note.strip()
    if not cleaned_note:
        raise ValidationError("A resolution note is required.")

    if incident.status not in {Status.TRIAGED, Status.IN_PROGRESS, Status.PENDING_USER}:
        raise ValidationError("Incident must be active before it can be resolved.")

    with transaction.atomic():
        change_incident_status(incident, Status.RESOLVED, actor=actor)
        incident.resolution_note = cleaned_note
        incident.resolved_at = timezone.now()
        incident.save(update_fields=["resolution_note", "resolved_at", "updated_at"])
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="resolution",
            old_value="",
            new_value=cleaned_note,
        )

    return incident


def close_incident(
    incident: Incident,
    *,
    actor=None,
) -> Incident:
    if incident.status != Status.RESOLVED:
        raise ValidationError("Only resolved incidents can be closed.")

    with transaction.atomic():
        change_incident_status(incident, Status.CLOSED, actor=actor)
        incident.closed_at = timezone.now()
        incident.save(update_fields=["closed_at", "updated_at"])

    return incident


def assign_incident(
    incident: Incident,
    *,
    assignee=None,
    support_team=None,
    actor=None,
) -> Incident:
    old_assignee = incident.assignee
    old_team = incident.support_team

    with transaction.atomic():
        updated_fields = []

        if old_assignee != assignee:
            incident.assignee = assignee
            updated_fields.append("assignee")
            AuditLog.objects.create(
                incident=incident,
                actor=actor,
                field_name="assignee",
                old_value=old_assignee.username if old_assignee else "Unassigned",
                new_value=assignee.username if assignee else "Unassigned",
            )

        if old_team != support_team:
            incident.support_team = support_team
            updated_fields.append("support_team")
            AuditLog.objects.create(
                incident=incident,
                actor=actor,
                field_name="support_team",
                old_value=old_team.name if old_team else "Unassigned",
                new_value=support_team.name if support_team else "Unassigned",
            )

        if updated_fields:
            updated_fields.append("updated_at")
            incident.save(update_fields=updated_fields)

            if incident.status == Status.NEW:
                change_incident_status(incident, Status.TRIAGED, actor=actor)

    return incident


def add_comment(
    incident: Incident,
    *,
    author,
    body: str,
    is_internal: bool = False,
) -> IncidentComment:
    cleaned_body = body.strip()
    if not cleaned_body:
        raise ValidationError("Comment body cannot be empty.")

    return IncidentComment.objects.create(
        incident=incident,
        author=author,
        body=cleaned_body,
        is_internal=is_internal,
    )