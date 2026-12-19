from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    DEFAULT_SLA_TARGETS,
    AuditLog,
    EscalationEvent,
    EscalationRule,
    EscalationTrigger,
    Incident,
    Priority,
    SLAPolicy,
    Status,
)
from .notifications import notify_incident_escalated

PRIORITY_ORDER = [Priority.LOW, Priority.MEDIUM, Priority.HIGH, Priority.CRITICAL]


def get_policy_for_priority(priority: str) -> dict:
    policy = SLAPolicy.objects.filter(priority=priority, is_active=True).first()
    if policy:
        return {
            "response": policy.response_time_minutes,
            "resolution": policy.resolution_time_minutes,
            "warning": policy.warning_threshold_percent,
        }
    return DEFAULT_SLA_TARGETS.get(priority, DEFAULT_SLA_TARGETS[Priority.MEDIUM])


def apply_sla_policy(incident: Incident, *, base_time=None, save: bool = True) -> Incident:
    base = base_time or incident.created_at or timezone.now()
    cfg = get_policy_for_priority(incident.priority)
    incident.response_due_at = base + timedelta(minutes=cfg["response"])
    incident.resolution_due_at = base + timedelta(minutes=cfg["resolution"])
    if save and incident.pk:
        incident.save(update_fields=["response_due_at", "resolution_due_at", "updated_at"])
    return incident


def _format_duration(seconds: float) -> str:
    abs_secs = abs(int(seconds))
    days, rem = divmod(abs_secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{max(1, minutes)}m" if abs_secs >= 60 else "<1m"


def get_sla_status(incident: Incident, now=None) -> dict:
    """Compute live SLA status, deadlines, elapsed %, and human-readable countdown."""
    current = now or timezone.now()
    cfg = get_policy_for_priority(incident.priority)
    warn_pct = cfg["warning"]

    # Response / Acknowledgment SLA
    if incident.acknowledged_at:
        ack_mins = max(0.0, (incident.acknowledged_at - incident.created_at).total_seconds() / 60.0)
        resp_breached = bool(
            incident.sla_response_breached
            or (incident.response_due_at and incident.acknowledged_at > incident.response_due_at)
        )
        response_state = "MISSED" if resp_breached else "MET"
        response_display = f"Ack in {_format_duration(ack_mins * 60)}"
    elif incident.response_due_at:
        remaining = (incident.response_due_at - current).total_seconds()
        total = max(1.0, (incident.response_due_at - incident.created_at).total_seconds())
        elapsed_pct = min(100.0, max(0.0, ((current - incident.created_at).total_seconds() / total) * 100.0))
        if remaining < 0 or incident.sla_response_breached:
            response_state = "BREACHED"
            response_display = f"Overdue {_format_duration(remaining)}"
        elif elapsed_pct >= warn_pct:
            response_state = "AT_RISK"
            response_display = f"Due in {_format_duration(remaining)}"
        else:
            response_state = "ON_TRACK"
            response_display = f"Due in {_format_duration(remaining)}"
    else:
        ack_mins = None
        response_state = "ON_TRACK"
        response_display = "No deadline"

    # Resolution SLA
    resolved_ref = incident.resolved_at or (incident.closed_at if incident.status == Status.CLOSED else None)
    elapsed_percent = 0
    if resolved_ref:
        res_breached = bool(
            incident.sla_resolution_breached
            or (incident.resolution_due_at and resolved_ref > incident.resolution_due_at)
        )
        res_seconds = max(0.0, (resolved_ref - incident.created_at).total_seconds())
        resolution_state = "MISSED" if res_breached else "MET"
        resolution_display = f"Resolved in {_format_duration(res_seconds)}"
        elapsed_percent = 100 if res_breached else min(100, int((res_seconds / max(1.0, (incident.resolution_due_at - incident.created_at).total_seconds())) * 100)) if incident.resolution_due_at else 0
    elif incident.resolution_due_at:
        remaining = (incident.resolution_due_at - current).total_seconds()
        total = max(1.0, (incident.resolution_due_at - incident.created_at).total_seconds())
        elapsed_percent = max(0, int(((current - incident.created_at).total_seconds() / total) * 100.0))
        if remaining < 0 or incident.sla_resolution_breached:
            resolution_state = "BREACHED"
            resolution_display = f"Overdue {_format_duration(remaining)}"
        elif elapsed_percent >= warn_pct:
            resolution_state = "AT_RISK"
            resolution_display = f"Due in {_format_duration(remaining)}"
        else:
            resolution_state = "ON_TRACK"
            resolution_display = f"Due in {_format_duration(remaining)}"
    else:
        resolution_state = "ON_TRACK"
        resolution_display = "No deadline"

    # Overall state prioritizing worst active condition
    if resolution_state == "BREACHED" or (not incident.acknowledged_at and response_state == "BREACHED"):
        overall_state = "BREACHED"
        label = "Breached"
        css_class = "sla-breached"
    elif resolution_state == "AT_RISK" or (not incident.acknowledged_at and response_state == "AT_RISK"):
        overall_state = "AT_RISK"
        label = "At risk"
        css_class = "sla-at-risk"
    elif resolution_state == "MISSED":
        overall_state = "MISSED"
        label = "SLA missed"
        css_class = "sla-missed"
    elif resolution_state == "MET":
        overall_state = "MET"
        label = "SLA met"
        css_class = "sla-met"
    else:
        overall_state = "ON_TRACK"
        label = "On track"
        css_class = "sla-on-track"

    return {
        "state": overall_state,
        "label": label,
        "css_class": css_class,
        "response_state": response_state,
        "response_display": response_display,
        "resolution_state": resolution_state,
        "resolution_display": resolution_display,
        "elapsed_percent": min(100, elapsed_percent),
    }


def _bump_priority(current_priority: str) -> str:
    try:
        idx = PRIORITY_ORDER.index(current_priority)
    except ValueError:
        return current_priority
    if idx < len(PRIORITY_ORDER) - 1:
        return PRIORITY_ORDER[idx + 1]
    return current_priority


def recalculate_sla_flags(incident: Incident, now=None, save: bool = True) -> bool:
    current = now or timezone.now()
    changed_fields = []

    resp_check_time = incident.acknowledged_at or current
    if (
        incident.response_due_at
        and not incident.sla_response_breached
        and resp_check_time > incident.response_due_at
    ):
        incident.sla_response_breached = True
        changed_fields.append("sla_response_breached")

    res_check_time = incident.resolved_at or (incident.closed_at if incident.status == Status.CLOSED else current)
    if (
        incident.resolution_due_at
        and not incident.sla_resolution_breached
        and res_check_time > incident.resolution_due_at
    ):
        incident.sla_resolution_breached = True
        changed_fields.append("sla_resolution_breached")

    if changed_fields and save and incident.pk:
        changed_fields.append("updated_at")
        incident.save(update_fields=changed_fields)

    return bool(changed_fields)


def escalate_incident(
    incident: Incident,
    *,
    reason: str,
    actor=None,
    bump_priority: bool = False,
    rule=None,
    trigger_type: str = "MANUAL",
    to_team_lead: bool = True,
    to_admins: bool = True,
    to_assignee: bool = True,
) -> EscalationEvent:
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("An escalation reason is required.")

    now = timezone.now()
    prev_priority = incident.priority
    new_priority = _bump_priority(prev_priority) if bump_priority else prev_priority

    with transaction.atomic():
        incident.escalation_level = (incident.escalation_level or 0) + 1
        incident.escalated_at = now
        incident.escalation_reason = cleaned_reason[:255]
        update_fields = ["escalation_level", "escalated_at", "escalation_reason", "updated_at"]

        if new_priority != prev_priority:
            incident.priority = new_priority
            update_fields.append("priority")
            AuditLog.objects.create(
                incident=incident,
                actor=actor,
                field_name="priority",
                old_value=prev_priority,
                new_value=new_priority,
            )

        incident.save(update_fields=update_fields)

        event = EscalationEvent.objects.create(
            incident=incident,
            rule=rule,
            triggered_by=actor,
            trigger_type=trigger_type,
            reason=cleaned_reason[:255],
            previous_priority=prev_priority,
            new_priority=new_priority,
            escalation_level=incident.escalation_level,
        )
        AuditLog.objects.create(
            incident=incident,
            actor=actor,
            field_name="escalation",
            old_value=f"L{incident.escalation_level - 1}",
            new_value=f"L{incident.escalation_level}: {cleaned_reason[:200]}",
            is_internal=True,
        )

    transaction.on_commit(
        lambda: notify_incident_escalated(
            incident,
            reason=cleaned_reason,
            escalation_level=incident.escalation_level,
            to_team_lead=to_team_lead,
            to_admins=to_admins,
            to_assignee=to_assignee,
            actor=actor,
        )
    )
    return event


def _rule_matches(rule: EscalationRule, incident: Incident, sla_info: dict, now) -> tuple[bool, str]:
    if rule.priority and rule.priority != incident.priority:
        return False, ""

    if rule.trigger_type == EscalationTrigger.RESPONSE_BREACH:
        if incident.acknowledged_at or not incident.response_due_at:
            return False, ""
        deadline = incident.response_due_at + timedelta(minutes=rule.threshold_minutes)
        if now >= deadline:
            return True, f"Rule '{rule.name}': response SLA breached."

    elif rule.trigger_type == EscalationTrigger.RESOLUTION_BREACH:
        if not incident.resolution_due_at:
            return False, ""
        deadline = incident.resolution_due_at + timedelta(minutes=rule.threshold_minutes)
        if now >= deadline:
            return True, f"Rule '{rule.name}': resolution SLA breached."

    elif rule.trigger_type == EscalationTrigger.AT_RISK:
        if sla_info["state"] == "AT_RISK":
            return True, f"Rule '{rule.name}': incident approaching SLA deadline ({sla_info['elapsed_percent']}% elapsed)."

    elif rule.trigger_type == EscalationTrigger.UNASSIGNED_MINUTES:
        if incident.assignee_id is not None:
            return False, ""
        age_minutes = (now - incident.created_at).total_seconds() / 60.0
        if age_minutes >= rule.threshold_minutes:
            return True, f"Rule '{rule.name}': unassigned for {int(age_minutes)} minutes."

    return False, ""


def evaluate_escalations(*, now=None, dry_run: bool = False) -> dict:
    """Evaluate active incidents for SLA breaches and trigger matching escalation rules idempotently."""
    current = now or timezone.now()
    active_incidents = list(
        Incident.objects.exclude(status__in=[Status.RESOLVED, Status.CLOSED])
        .select_related("assignee", "support_team", "reporter", "service")
    )
    rules = list(EscalationRule.objects.filter(is_active=True))

    breaches_marked = 0
    escalations_triggered = 0

    existing_pairs = set(
        EscalationEvent.objects.filter(
            incident__in=active_incidents,
            rule__isnull=False,
        ).values_list("incident_id", "rule_id")
    )

    for incident in active_incidents:
        if dry_run:
            if recalculate_sla_flags(incident, now=current, save=False):
                breaches_marked += 1
        else:
            if recalculate_sla_flags(incident, now=current, save=True):
                breaches_marked += 1

        sla_info = get_sla_status(incident, now=current)

        for rule in rules:
            if (incident.pk, rule.pk) in existing_pairs:
                continue
            matched, reason = _rule_matches(rule, incident, sla_info, current)
            if not matched:
                continue

            escalations_triggered += 1
            if not dry_run:
                escalate_incident(
                    incident,
                    reason=reason,
                    actor=None,
                    bump_priority=rule.bump_priority,
                    rule=rule,
                    trigger_type=rule.trigger_type,
                    to_team_lead=rule.escalate_to_team_lead,
                    to_admins=rule.escalate_to_admins,
                    to_assignee=rule.notify_assignee,
                )
                existing_pairs.add((incident.pk, rule.pk))

    return {
        "checked": len(active_incidents),
        "breaches_marked": breaches_marked,
        "escalations_triggered": escalations_triggered,
    }
