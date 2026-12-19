import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from accounts.models import Role, SupportTeam, User
from .attachments import validate_attachment_file
from .models import AuditLog, Incident, IncidentAttachment, IncidentComment, Priority, Status
from .notifications import (
    notify_incident_assigned,
    notify_incident_closed,
    notify_incident_comment,
    notify_incident_created,
    notify_incident_reopened,
    notify_incident_resolved,
    notify_incident_status_changed,
)
from .sla import (
    apply_sla_policy,
    exclude_from_sla_clock,
    lock_incident,
    recalculate_sla_flags,
    resume_sla_clock,
)

# Plain status changes only. Resolving, closing and reopening carry extra data
# (notes, reasons, timestamps) and must go through their own functions below.
logger = logging.getLogger(__name__)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    Status.NEW: {Status.TRIAGED, Status.IN_PROGRESS},
    Status.TRIAGED: {Status.IN_PROGRESS, Status.PENDING_USER},
    Status.IN_PROGRESS: {Status.PENDING_USER},
    Status.PENDING_USER: {Status.IN_PROGRESS},
}


def resolve_support_team(service=None, explicit_team=None):
    """Determine the target support team from explicit choice, service default, or Help Desk fallback."""
    if explicit_team is not None:
        return explicit_team
    if service is not None and service.default_support_team and service.default_support_team.is_active:
        return service.default_support_team
    return SupportTeam.objects.filter(name="Help Desk", is_active=True).first()


def select_least_loaded_agent(support_team):
    """Select the team's active AGENT with the fewest open incidents, skipping agents at capacity."""
    if support_team is None:
        return None
    open_filter = ~Q(assigned_incidents__status__in=[Status.RESOLVED, Status.CLOSED])
    return (
        User.objects.filter(
            support_team=support_team,
            role=Role.AGENT,
            is_active=True,
        )
        .annotate(open_count=Count("assigned_incidents", filter=open_filter))
        .filter(open_count__lt=F("max_active_tickets"))
        .order_by("open_count", "pk")
        .first()
    )


def create_incident(
    *,
    reporter,
    title: str,
    description: str,
    priority: str = Priority.MEDIUM,
    service=None,
    support_team=None,
    assignee=None,
    auto_assign: bool = True,
) -> Incident:
    if priority not in Priority.values:
        raise ValidationError(f"Invalid priority: {priority}")

    cleaned_title = (title or "").strip()
    cleaned_description = (description or "").strip()
    if not cleaned_title:
        raise ValidationError("Title is required.")
    if not cleaned_description:
        raise ValidationError("Description is required.")

    target_team = resolve_support_team(service=service, explicit_team=support_team)
    target_assignee = assignee

    now = timezone.now()
    with transaction.atomic():
        if target_assignee is None and auto_assign and target_team is not None:
            # Serialize auto-assignment per team so simultaneous tickets can't exceed an agent's limit.
            SupportTeam.objects.select_for_update().get(pk=target_team.pk)
            target_assignee = select_least_loaded_agent(target_team)

        incident = Incident.objects.create(
            reporter=reporter,
            title=cleaned_title,
            description=cleaned_description,
            priority=priority,
            service=service,
            support_team=target_team,
            assignee=target_assignee,
            assigned_at=now if target_assignee else None,
        )
        apply_sla_policy(incident, base_time=incident.created_at, save=True)

        AuditLog.objects.create(
            incident=incident,
            actor=reporter,
            field_name="status",
            old_value="",
            new_value=incident.status,
        )
        if target_team:
            AuditLog.objects.create(
                incident=incident,
                actor=None,
                field_name="support_team",
                old_value="Unassigned",
                new_value=target_team.name,
            )
        if target_assignee:
            AuditLog.objects.create(
                incident=incident,
                actor=None,
                field_name="assignee",
                old_value="Unassigned",
                new_value=target_assignee.username,
            )

    transaction.on_commit(lambda: notify_incident_created(incident))
    return incident


def acknowledge_incident(incident: Incident, *, actor=None) -> Incident:
    """Record first acknowledgment timestamp for SLA response-time tracking."""
    now = timezone.now()
    with transaction.atomic():
        lock_incident(incident)
        if incident.acknowledged_at is not None:
            return incident

        incident.acknowledged_at = now
        update_fields = ["acknowledged_at", "updated_at"]
        if incident.response_due_at and now > incident.response_due_at:
            incident.sla_response_breached = True
            update_fields.append("sla_response_breached")
        incident.save(update_fields=update_fields)
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="acknowledged",
            old_value="",
            new_value=now.strftime("%Y-%m-%d %H:%M UTC"),
        )
    return incident


def change_incident_status(
    incident: Incident,
    new_status: str,
    actor=None,
    *,
    notify: bool = True,
) -> Incident:
    if new_status not in Status.values:
        raise ValidationError(f"Invalid status: {new_status}")

    now = timezone.now()
    with transaction.atomic():
        lock_incident(incident)
        old_status = incident.status
        if old_status == new_status:
            return incident

        if new_status in {Status.RESOLVED, Status.CLOSED}:
            raise ValidationError("Use the Resolve or Close action to complete an incident.")
        if not incident.is_open:
            raise ValidationError("Use the Reopen action to resume a resolved or closed incident.")
        if new_status not in ALLOWED_TRANSITIONS.get(old_status, set()):
            raise ValidationError(
                f"Cannot transition incident from {old_status} to {new_status}."
            )

        incident.status = new_status
        update_fields = ["status", "updated_at"]
        if new_status == Status.PENDING_USER:
            incident.sla_paused_at = now
            update_fields.append("sla_paused_at")
        else:
            update_fields.extend(resume_sla_clock(incident, now))

        # Automatically record acknowledgment when staff moves ticket out of NEW
        if (
            old_status == Status.NEW
            and incident.acknowledged_at is None
            and actor is not None
            and getattr(actor, "is_service_desk_staff", False)
        ):
            incident.acknowledged_at = now
            update_fields.append("acknowledged_at")
            if incident.response_due_at and now > incident.response_due_at:
                incident.sla_response_breached = True
                update_fields.append("sla_response_breached")

        incident.save(update_fields=update_fields)
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="status",
            old_value=old_status,
            new_value=new_status,
        )

    if notify:
        transaction.on_commit(
            lambda: notify_incident_status_changed(
                incident,
                old_status=old_status,
                new_status=new_status,
                actor=actor,
            )
        )
    return incident


def resolve_incident(
    incident: Incident,
    *,
    resolution_note: str,
    actor=None,
) -> Incident:
    cleaned_note = (resolution_note or "").strip()
    if not cleaned_note:
        raise ValidationError("A resolution note is required.")

    now = timezone.now()
    with transaction.atomic():
        lock_incident(incident)
        if incident.status not in {Status.TRIAGED, Status.IN_PROGRESS, Status.PENDING_USER}:
            raise ValidationError("Incident must be active before it can be resolved.")

        old_status = incident.status
        incident.resolution_note = cleaned_note
        incident.resolved_at = now
        incident.status = Status.RESOLVED
        update_fields = ["resolution_note", "resolved_at", "status", "updated_at"]
        update_fields.extend(resume_sla_clock(incident, now))

        if incident.acknowledged_at is None:
            incident.acknowledged_at = now
            update_fields.append("acknowledged_at")
            if incident.response_due_at and now > incident.response_due_at:
                incident.sla_response_breached = True
                update_fields.append("sla_response_breached")

        if incident.resolution_due_at and now > incident.resolution_due_at:
            incident.sla_resolution_breached = True
            update_fields.append("sla_resolution_breached")

        incident.save(update_fields=update_fields)
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="status",
            old_value=old_status,
            new_value=Status.RESOLVED,
        )
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="resolution",
            old_value="",
            new_value=cleaned_note[:255],
        )

    transaction.on_commit(lambda: notify_incident_resolved(incident, actor=actor))
    return incident


def close_incident(
    incident: Incident,
    *,
    actor=None,
) -> Incident:
    now = timezone.now()
    with transaction.atomic():
        lock_incident(incident)
        if incident.status != Status.RESOLVED:
            raise ValidationError("Only resolved incidents can be closed.")

        old_status = incident.status
        incident.status = Status.CLOSED
        incident.closed_at = now
        incident.save(update_fields=["status", "closed_at", "updated_at"])
        recalculate_sla_flags(incident, now=now, save=True)
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="status",
            old_value=old_status,
            new_value=Status.CLOSED,
        )

    transaction.on_commit(lambda: notify_incident_closed(incident, actor=actor))
    return incident


def reopen_incident(
    incident: Incident,
    *,
    reason: str,
    actor=None,
) -> Incident:
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("Please provide a reason for reopening this incident.")

    now = timezone.now()
    with transaction.atomic():
        lock_incident(incident)
        if incident.status not in {Status.RESOLVED, Status.CLOSED}:
            raise ValidationError("Only resolved or closed incidents can be reopened.")

        old_status = incident.status
        # Time spent resolved doesn't count: the ticket resumes with the time it had left.
        exclude_from_sla_clock(incident, incident.resolved_at or incident.closed_at or now, now)
        # Recompute in case the priority was edited while the ticket was resolved.
        apply_sla_policy(incident, save=False)
        incident.status = Status.IN_PROGRESS
        incident.closed_at = None
        incident.resolved_at = None
        incident.reopened_at = now
        incident.reopen_count = (incident.reopen_count or 0) + 1
        incident.save(
            update_fields=[
                "status",
                "closed_at",
                "resolved_at",
                "reopened_at",
                "reopen_count",
                "sla_paused_duration",
                "response_due_at",
                "resolution_due_at",
                "updated_at",
            ]
        )
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="status",
            old_value=old_status,
            new_value=Status.IN_PROGRESS,
        )
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="reopened",
            old_value=str(incident.reopen_count - 1),
            new_value=cleaned_reason[:255],
        )

    transaction.on_commit(
        lambda: notify_incident_reopened(incident, reason=cleaned_reason, actor=actor)
    )
    return incident


def assign_incident(
    incident: Incident,
    *,
    assignee=None,
    support_team=None,
    actor=None,
) -> Incident:
    now = timezone.now()

    with transaction.atomic():
        lock_incident(incident)
        old_assignee = incident.assignee
        old_team = incident.support_team
        updated_fields = []

        if old_assignee != assignee:
            incident.assignee = assignee
            incident.assigned_at = now if assignee else None
            updated_fields.extend(["assignee", "assigned_at"])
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

            if incident.status == Status.NEW and (assignee is not None or support_team is not None):
                change_incident_status(incident, Status.TRIAGED, actor=actor, notify=False)

    if old_assignee != assignee or old_team != support_team:
        transaction.on_commit(
            lambda: notify_incident_assigned(
                incident,
                previous_assignee=old_assignee,
                previous_team=old_team,
                actor=actor,
            )
        )

    return incident


def add_comment(
    incident: Incident,
    *,
    author,
    body: str,
    is_internal: bool = False,
) -> IncidentComment:
    cleaned_body = (body or "").strip()
    if not cleaned_body:
        raise ValidationError("Comment body cannot be empty.")

    with transaction.atomic():
        lock_incident(incident)
        comment = IncidentComment.objects.create(
            incident=incident,
            author=author,
            body=cleaned_body,
            is_internal=is_internal,
        )
        # First public staff comment counts as acknowledgment
        if (
            not is_internal
            and incident.acknowledged_at is None
            and getattr(author, "is_service_desk_staff", False)
            and author.pk != incident.reporter_id
        ):
            acknowledge_incident(incident, actor=author)

        AuditLog.objects.create(
            incident=incident,
            actor=author,
            field_name="internal_comment" if is_internal else "comment",
            old_value="",
            new_value=(cleaned_body[:120] + "...") if len(cleaned_body) > 120 else cleaned_body,
            is_internal=is_internal,
        )

        # The requester has answered, so hand the ticket back and restart the SLA clock.
        # The comment email already tells the assignee, so skip the status email.
        if (
            not is_internal
            and author.pk == incident.reporter_id
            and incident.status == Status.PENDING_USER
        ):
            change_incident_status(incident, Status.IN_PROGRESS, actor=author, notify=False)

    transaction.on_commit(lambda: notify_incident_comment(incident, comment))
    return comment


def add_attachment(
    incident: Incident,
    *,
    uploaded_by,
    uploaded_file,
    is_internal: bool = False,
) -> IncidentAttachment:
    existing_count = incident.attachments.count()
    clean_name, content_type = validate_attachment_file(
        uploaded_file,
        existing_count=existing_count,
    )

    stored_name = None
    try:
        with transaction.atomic():
            attachment = IncidentAttachment.objects.create(
                incident=incident,
                uploaded_by=uploaded_by,
                file=uploaded_file,
                original_filename=clean_name,
                content_type=content_type,
                file_size=uploaded_file.size,
                is_internal=is_internal,
            )
            stored_name = attachment.file.name
            AuditLog.objects.create(
                incident=incident,
                actor=uploaded_by,
                field_name="internal_attachment" if is_internal else "attachment",
                old_value="",
                new_value=f"Uploaded {clean_name} ({attachment.file_size_display})",
                is_internal=is_internal,
            )
    except Exception:
        # The database rolled back, so don't leave an unreferenced file in storage.
        if stored_name:
            try:
                IncidentAttachment._meta.get_field("file").storage.delete(stored_name)
            except Exception:
                logger.exception("Could not remove orphaned attachment file %s", stored_name)
        raise
    return attachment


def delete_attachment(attachment: IncidentAttachment, *, actor=None) -> None:
    incident = attachment.incident
    filename = attachment.original_filename
    is_internal = attachment.is_internal
    file_field = attachment.file
    with transaction.atomic():
        attachment.delete()
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="internal_attachment" if is_internal else "attachment",
            old_value=filename,
            new_value="Removed",
            is_internal=is_internal,
        )
    def remove_stored_file():
        # The record is already gone, so a storage outage must not turn into an error page.
        try:
            file_field.delete(save=False)
        except Exception:
            logger.exception("Could not remove attachment file %s from storage", file_field.name)

    transaction.on_commit(remove_stored_file)
