import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse

from accounts.models import Role, User
from .models import NotificationLog, NotificationStatus

logger = logging.getLogger(__name__)


def _incident_url(incident) -> str:
    path = reverse("incident_detail", kwargs={"pk": incident.pk})
    if settings.SITE_BASE_URL:
        return f"{settings.SITE_BASE_URL}{path}"
    return path


def _collect_emails(users) -> list[str]:
    seen = set()
    emails = []
    for user in users:
        if user is None or not getattr(user, "is_active", False):
            continue
        email = (getattr(user, "email", "") or "").strip().lower()
        if email and email not in seen:
            seen.add(email)
            emails.append(email)
    return emails


def _team_leads(team):
    if team is None:
        return []
    return list(
        User.objects.filter(
            role=Role.TEAM_LEAD,
            support_team=team,
            is_active=True,
        ).exclude(email="")
    )


def _admins():
    return list(User.objects.filter(role=Role.ADMIN, is_active=True).exclude(email=""))


def send_incident_email(
    *,
    incident,
    event_type: str,
    subject: str,
    headline: str,
    summary_lines: list[str],
    recipients: list[str],
) -> int:
    """Send plain-text + HTML email to each recipient and record NotificationLog entries."""
    unique_recipients = []
    seen = set()
    for addr in recipients:
        norm = (addr or "").strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            unique_recipients.append(norm)

    if not unique_recipients:
        return 0

    context = {
        "incident": incident,
        "headline": headline,
        "summary_lines": summary_lines,
        "incident_url": _incident_url(incident),
    }
    text_body = render_to_string("emails/incident_notification.txt", context)
    html_body = render_to_string("emails/incident_notification.html", context)

    sent_count = 0
    for recipient in unique_recipients:
        try:
            message = EmailMultiAlternatives(
                subject=subject,
                body=text_body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[recipient],
            )
            message.attach_alternative(html_body, "text/html")
            message.send(fail_silently=False)
            NotificationLog.objects.create(
                incident=incident,
                event_type=event_type,
                recipient_email=recipient,
                subject=subject[:255],
                status=NotificationStatus.SENT,
            )
            sent_count += 1
        except Exception as exc:
            logger.exception("Failed sending %s email for %s to %s", event_type, incident.ticket_key, recipient)
            NotificationLog.objects.create(
                incident=incident,
                event_type=event_type,
                recipient_email=recipient,
                subject=subject[:255],
                status=NotificationStatus.FAILED,
                error_message=str(exc),
            )
    return sent_count


def notify_incident_created(incident):
    users = [incident.reporter, incident.assignee, *_team_leads(incident.support_team)]
    lines = [
        f"Title: {incident.title}",
        f"Priority: {incident.get_priority_display()}",
        f"Status: {incident.get_status_display()}",
        f"Service: {incident.service.name if incident.service else 'Unassigned'}",
        f"Support team: {incident.support_team.name if incident.support_team else 'Unassigned'}",
        f"Assignee: {incident.assignee.username if incident.assignee else 'Unassigned'}",
    ]
    if incident.resolution_due_at:
        lines.append(f"Target resolution: {incident.resolution_due_at.strftime('%Y-%m-%d %H:%M UTC')}")

    return send_incident_email(
        incident=incident,
        event_type="CREATED",
        subject=f"[{incident.ticket_key}] Incident Created: {incident.title}",
        headline=f"New incident {incident.ticket_key} has been logged",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_assigned(incident, *, previous_assignee=None, previous_team=None, actor=None):
    users = [incident.assignee, previous_assignee, incident.reporter]
    if actor is not None:
        users = [u for u in users if u is None or u.pk != actor.pk]

    lines = [
        f"Support team: {incident.support_team.name if incident.support_team else 'Unassigned'}",
        f"Assignee: {incident.assignee.username if incident.assignee else 'Unassigned'}",
    ]
    if previous_assignee != incident.assignee:
        prev_name = previous_assignee.username if previous_assignee else "Unassigned"
        lines.append(f"Previous assignee: {prev_name}")
    if previous_team != incident.support_team:
        prev_team_name = previous_team.name if previous_team else "Unassigned"
        lines.append(f"Previous team: {prev_team_name}")
    if actor:
        lines.append(f"Updated by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="ASSIGNED",
        subject=f"[{incident.ticket_key}] Assignment Updated: {incident.title}",
        headline=f"Assignment changed on {incident.ticket_key}",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_comment(incident, comment):
    if comment.is_internal:
        # Internal comments MUST NEVER be sent to the reporter / End User
        users = [incident.assignee, *_team_leads(incident.support_team)]
        event_type = "INTERNAL_COMMENT"
        subject = f"[{incident.ticket_key}] Internal Note Added: {incident.title}"
        headline = f"New internal note on {incident.ticket_key}"
    else:
        users = [incident.reporter, incident.assignee]
        event_type = "COMMENT"
        subject = f"[{incident.ticket_key}] New Comment: {incident.title}"
        headline = f"New comment on {incident.ticket_key}"

    users = [u for u in users if u is not None and u.pk != comment.author_id]
    excerpt = comment.body if len(comment.body) <= 400 else f"{comment.body[:397]}..."
    lines = [
        f"Author: {comment.author.username}",
        f"Comment: {excerpt}",
    ]

    return send_incident_email(
        incident=incident,
        event_type=event_type,
        subject=subject,
        headline=headline,
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_status_changed(incident, *, old_status: str, new_status: str, actor=None):
    users = [incident.reporter, incident.assignee]
    if actor is not None:
        users = [u for u in users if u is None or u.pk != actor.pk]

    lines = [
        f"Previous status: {old_status}",
        f"New status: {new_status}",
    ]
    if actor:
        lines.append(f"Updated by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="STATUS_CHANGED",
        subject=f"[{incident.ticket_key}] Status Changed to {new_status}: {incident.title}",
        headline=f"Incident {incident.ticket_key} status updated",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_resolved(incident, *, actor=None):
    users = [incident.reporter, incident.assignee]
    if actor is not None:
        users = [u for u in users if u is None or u.pk != actor.pk or u.pk == incident.reporter_id]

    lines = [
        f"Status: {incident.get_status_display()}",
        f"Resolution note: {incident.resolution_note}",
    ]
    if actor:
        lines.append(f"Resolved by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="RESOLVED",
        subject=f"[{incident.ticket_key}] Incident Resolved: {incident.title}",
        headline=f"Incident {incident.ticket_key} has been resolved",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_closed(incident, *, actor=None):
    users = [incident.reporter, incident.assignee]
    if actor is not None:
        users = [u for u in users if u is None or u.pk != actor.pk or u.pk == incident.reporter_id]

    lines = [
        f"Status: {incident.get_status_display()}",
        f"Resolution note: {incident.resolution_note or 'Completed'}",
    ]
    if actor:
        lines.append(f"Closed by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="CLOSED",
        subject=f"[{incident.ticket_key}] Incident Closed: {incident.title}",
        headline=f"Incident {incident.ticket_key} has been closed",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_reopened(incident, *, reason: str, actor=None):
    users = [incident.assignee, *_team_leads(incident.support_team), incident.reporter]
    if actor is not None:
        users = [u for u in users if u is None or u.pk != actor.pk]

    lines = [
        f"Status: {incident.get_status_display()}",
        f"Reopen count: {incident.reopen_count}",
        f"Reason: {reason}",
    ]
    if actor:
        lines.append(f"Reopened by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="REOPENED",
        subject=f"[{incident.ticket_key}] Incident Reopened: {incident.title}",
        headline=f"Incident {incident.ticket_key} was reopened",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )


def notify_incident_escalated(
    incident,
    *,
    reason: str,
    escalation_level: int,
    to_team_lead: bool = True,
    to_admins: bool = True,
    to_assignee: bool = True,
    actor=None,
):
    users = []
    if to_assignee and incident.assignee:
        users.append(incident.assignee)
    if to_team_lead:
        users.extend(_team_leads(incident.support_team))
    if to_admins:
        users.extend(_admins())

    lines = [
        f"Escalation level: L{escalation_level}",
        f"Priority: {incident.get_priority_display()}",
        f"Support team: {incident.support_team.name if incident.support_team else 'Unassigned'}",
        f"Assignee: {incident.assignee.username if incident.assignee else 'Unassigned'}",
        f"Reason: {reason}",
    ]
    if actor:
        lines.append(f"Escalated by: {actor.username}")

    return send_incident_email(
        incident=incident,
        event_type="ESCALATED",
        subject=f"[{incident.ticket_key}] ESCALATED (L{escalation_level}): {incident.title}",
        headline=f"Incident {incident.ticket_key} escalated to Level {escalation_level}",
        summary_lines=lines,
        recipients=_collect_emails(users),
    )
