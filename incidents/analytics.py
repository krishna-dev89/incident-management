from datetime import timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from accounts.models import Role, SupportTeam, User
from .models import AuditLog, Incident, Priority, Service, Status
from .sla import get_sla_status, resolution_overdue_q

OPEN_STATUSES = [Status.NEW, Status.TRIAGED, Status.IN_PROGRESS, Status.PENDING_USER]


def _duration_to_minutes(value):
    if value is None:
        return None
    if isinstance(value, timedelta):
        return round(max(0.0, value.total_seconds() / 60.0), 1)
    return None


def _safe_avg_minutes(queryset, start_field: str, end_field: str):
    """Cross-DB average duration in minutes using SQL aggregation on PostgreSQL & SQLite."""
    filtered = queryset.filter(**{f"{start_field}__isnull": False, f"{end_field}__isnull": False})
    agg = filtered.aggregate(
        avg_duration=Avg(
            ExpressionWrapper(
                F(end_field) - F(start_field),
                output_field=DurationField(),
            )
        )
    )
    minutes = _duration_to_minutes(agg["avg_duration"])
    if minutes is not None:
        return minutes

    # Fallback only if backend returns unsupported type for DurationField subtraction
    rows = list(filtered.values_list(start_field, end_field)[:500])
    if not rows:
        return None
    total = sum(max(0.0, (end - start).total_seconds() / 60.0) for start, end in rows)
    return round(total / len(rows), 1)


def get_dashboard_summary(queryset, now=None) -> dict:
    """Compute live KPI summary metrics using a single SQL aggregation query plus SLA health."""
    current = now or timezone.now()
    today_start = current.replace(hour=0, minute=0, second=0, microsecond=0)

    agg = queryset.aggregate(
        total=Count("id"),
        open_count=Count("id", filter=Q(status__in=OPEN_STATUSES)),
        new_count=Count("id", filter=Q(status=Status.NEW)),
        in_progress_count=Count("id", filter=Q(status=Status.IN_PROGRESS)),
        pending_user_count=Count("id", filter=Q(status=Status.PENDING_USER)),
        critical_active=Count(
            "id",
            filter=Q(priority=Priority.CRITICAL) & ~Q(status=Status.CLOSED),
        ),
        unassigned_open=Count(
            "id",
            filter=Q(status__in=OPEN_STATUSES, assignee__isnull=True),
        ),
        resolved_count=Count("id", filter=Q(status=Status.RESOLVED)),
        closed_count=Count("id", filter=Q(status=Status.CLOSED)),
        resolved_today=Count("id", filter=Q(resolved_at__gte=today_start)),
        escalated_open=Count(
            "id",
            filter=Q(status__in=OPEN_STATUSES, escalation_level__gt=0),
        ),
        breached_active=Count(
            "id",
            filter=Q(status__in=OPEN_STATUSES)
            & (
                Q(sla_resolution_breached=True)
                | resolution_overdue_q(current)
                | (Q(acknowledged_at__isnull=True) & (Q(sla_response_breached=True) | Q(response_due_at__lt=current)))
            ),
        ),
        completed_total=Count("id", filter=Q(status__in=[Status.RESOLVED, Status.CLOSED])),
        completed_met=Count(
            "id",
            filter=Q(status__in=[Status.RESOLVED, Status.CLOSED], sla_resolution_breached=False)
            & (Q(resolution_due_at__isnull=True) | Q(resolved_at__isnull=True) | Q(resolved_at__lte=F("resolution_due_at"))),
        ),
    )

    completed_total = agg["completed_total"] or 0
    completed_met = agg["completed_met"] or 0
    sla_compliance = round((completed_met / completed_total) * 100, 1) if completed_total else 100.0

    avg_ack = _safe_avg_minutes(queryset, "created_at", "acknowledged_at")
    avg_resolution = _safe_avg_minutes(queryset, "created_at", "resolved_at")

    return {
        "total_count": agg["total"] or 0,
        "open_count": agg["open_count"] or 0,
        "new_count": agg["new_count"] or 0,
        "in_progress_count": agg["in_progress_count"] or 0,
        "pending_user_count": agg["pending_user_count"] or 0,
        "critical_count": agg["critical_active"] or 0,
        "unassigned_count": agg["unassigned_open"] or 0,
        "resolved_count": agg["resolved_count"] or 0,
        "closed_count": agg["closed_count"] or 0,
        "resolved_today": agg["resolved_today"] or 0,
        "escalated_count": agg["escalated_open"] or 0,
        "breached_active": agg["breached_active"] or 0,
        "sla_compliance": sla_compliance,
        "avg_ack_minutes": avg_ack,
        "avg_resolution_minutes": avg_resolution,
    }


def get_volume_series(queryset, days: int = 14, now=None) -> list[dict]:
    """Return zero-filled daily created vs resolved incident volume series."""
    current = now or timezone.now()
    start_date = (current - timedelta(days=days - 1)).date()
    start_dt = timezone.make_aware(
        timezone.datetime.combine(start_date, timezone.datetime.min.time()),
        timezone.get_current_timezone(),
    )

    created_rows = (
        queryset.filter(created_at__gte=start_dt)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
    )
    resolved_rows = (
        queryset.filter(resolved_at__gte=start_dt)
        .annotate(day=TruncDate("resolved_at"))
        .values("day")
        .annotate(count=Count("id"))
    )

    created_map = {row["day"]: row["count"] for row in created_rows if row["day"]}
    resolved_map = {row["day"]: row["count"] for row in resolved_rows if row["day"]}

    series = []
    max_val = 1
    for i in range(days):
        day = start_date + timedelta(days=i)
        c_val = created_map.get(day, 0)
        r_val = resolved_map.get(day, 0)
        max_val = max(max_val, c_val, r_val)
        series.append(
            {
                "date": day.strftime("%Y-%m-%d"),
                "label": day.strftime("%b %d"),
                "created": c_val,
                "resolved": r_val,
            }
        )

    for item in series:
        item["created_pct"] = round((item["created"] / max_val) * 100, 1)
        item["resolved_pct"] = round((item["resolved"] / max_val) * 100, 1)
    return series


def get_status_distribution(queryset) -> list[dict]:
    rows = {
        row["status"]: row["count"]
        for row in queryset.values("status").annotate(count=Count("id"))
    }
    total = sum(rows.values()) or 1
    result = []
    for value, label in Status.choices:
        count = rows.get(value, 0)
        result.append(
            {
                "status": value,
                "label": label,
                "count": count,
                "percent": round((count / total) * 100, 1) if rows else 0.0,
            }
        )
    return result


def get_priority_distribution(queryset) -> list[dict]:
    rows = {
        row["priority"]: row["count"]
        for row in queryset.values("priority").annotate(count=Count("id"))
    }
    total = sum(rows.values()) or 1
    result = []
    for value, label in Priority.choices:
        count = rows.get(value, 0)
        result.append(
            {
                "priority": value,
                "label": label,
                "count": count,
                "percent": round((count / total) * 100, 1) if rows else 0.0,
            }
        )
    return result


def get_service_distribution(queryset, limit: int = 8) -> list[dict]:
    rows = (
        queryset.values("service__name")
        .annotate(
            total=Count("id"),
            open_count=Count("id", filter=Q(status__in=OPEN_STATUSES)),
            breached_count=Count("id", filter=Q(sla_resolution_breached=True)),
        )
        .order_by("-total", "service__name")[:limit]
    )
    rows = list(rows)
    max_total = max((r["total"] for r in rows), default=1) or 1
    grand_total = sum(r["total"] for r in rows) or 1
    result = []
    for row in rows:
        result.append(
            {
                "name": row["service__name"] or "General / Uncategorized",
                "total": row["total"],
                "open_count": row["open_count"],
                "breached_count": row["breached_count"],
                "bar_pct": round((row["total"] / max_total) * 100, 1),
                "share_pct": round((row["total"] / grand_total) * 100, 1),
            }
        )
    return result


def get_sla_summary(queryset, now=None) -> dict:
    """Summarize live SLA state across the visible incident queryset."""
    current = now or timezone.now()
    counts = {
        "ON_TRACK": 0,
        "AT_RISK": 0,
        "BREACHED": 0,
        "MET": 0,
        "MISSED": 0,
    }
    incidents = queryset.select_related(None).only(
        "id",
        "priority",
        "status",
        "created_at",
        "acknowledged_at",
        "resolved_at",
        "closed_at",
        "response_due_at",
        "resolution_due_at",
        "sla_response_breached",
        "sla_resolution_breached",
        "sla_paused_at",
        "sla_paused_duration",
    )
    for incident in incidents.iterator(chunk_size=200):
        info = get_sla_status(incident, now=current)
        counts[info["state"]] = counts.get(info["state"], 0) + 1

    total = sum(counts.values())
    active_total = counts["ON_TRACK"] + counts["AT_RISK"] + counts["BREACHED"]
    completed_total = counts["MET"] + counts["MISSED"]
    compliance_rate = round((counts["MET"] / completed_total) * 100, 1) if completed_total else 100.0

    def _pct(val):
        return round((val / total) * 100, 1) if total else 0.0

    return {
        "total": total,
        "active_total": active_total,
        "completed_total": completed_total,
        "compliance_rate": compliance_rate,
        "on_track": counts["ON_TRACK"],
        "at_risk": counts["AT_RISK"],
        "breached": counts["BREACHED"],
        "met": counts["MET"],
        "missed": counts["MISSED"],
        "items": [
            {"key": "ON_TRACK", "label": "On track", "count": counts["ON_TRACK"], "pct": _pct(counts["ON_TRACK"]), "css": "sla-on-track"},
            {"key": "AT_RISK", "label": "At risk", "count": counts["AT_RISK"], "pct": _pct(counts["AT_RISK"]), "css": "sla-at-risk"},
            {"key": "BREACHED", "label": "Breached", "count": counts["BREACHED"], "pct": _pct(counts["BREACHED"]), "css": "sla-breached"},
            {"key": "MET", "label": "Met", "count": counts["MET"], "pct": _pct(counts["MET"]), "css": "sla-met"},
            {"key": "MISSED", "label": "Missed", "count": counts["MISSED"], "pct": _pct(counts["MISSED"]), "css": "sla-missed"},
        ],
    }


def get_priority_sla_breakdown(queryset) -> list[dict]:
    """PostgreSQL-aggregated SLA compliance and volume per priority."""
    rows = {
        row["priority"]: row
        for row in queryset.values("priority").annotate(
            total=Count("id"),
            open_count=Count("id", filter=Q(status__in=OPEN_STATUSES)),
            breached_count=Count(
                "id",
                filter=Q(sla_resolution_breached=True) | Q(sla_response_breached=True),
            ),
            completed=Count("id", filter=Q(status__in=[Status.RESOLVED, Status.CLOSED])),
            met=Count(
                "id",
                filter=Q(status__in=[Status.RESOLVED, Status.CLOSED], sla_resolution_breached=False),
            ),
        )
    }
    output = []
    for value, label in Priority.choices:
        data = rows.get(value, {})
        completed = data.get("completed", 0)
        met = data.get("met", 0)
        sub_qs = queryset.filter(priority=value)
        output.append(
            {
                "priority": value,
                "label": label,
                "total": data.get("total", 0),
                "open_count": data.get("open_count", 0),
                "breached_count": data.get("breached_count", 0),
                "compliance_pct": round((met / completed) * 100, 1) if completed else 100.0,
                "avg_ack_minutes": _safe_avg_minutes(sub_qs, "created_at", "acknowledged_at"),
                "avg_resolution_minutes": _safe_avg_minutes(sub_qs, "created_at", "resolved_at"),
            }
        )
    return output


def get_team_performance(teams_qs=None, incidents_qs=None) -> list[dict]:
    """Aggregate incident volume, SLA breaches, and MTTR per support team."""
    teams = teams_qs if teams_qs is not None else SupportTeam.objects.filter(is_active=True)
    base_qs = incidents_qs if incidents_qs is not None else Incident.objects.all()

    now = timezone.now()
    stats = {
        row["support_team_id"]: row
        for row in base_qs.values("support_team_id").annotate(
            total=Count("id"),
            open_count=Count("id", filter=Q(status__in=OPEN_STATUSES)),
            unassigned=Count("id", filter=Q(status__in=OPEN_STATUSES, assignee__isnull=True)),
            critical=Count("id", filter=Q(status__in=OPEN_STATUSES, priority=Priority.CRITICAL)),
            resolved=Count("id", filter=Q(status__in=[Status.RESOLVED, Status.CLOSED])),
            breached=Count(
                "id",
                filter=Q(sla_resolution_breached=True)
                | (Q(status__in=OPEN_STATUSES) & resolution_overdue_q(now)),
            ),
            met=Count(
                "id",
                filter=Q(status__in=[Status.RESOLVED, Status.CLOSED], sla_resolution_breached=False),
            ),
        )
    }

    results = []
    for team in teams.order_by("name"):
        row = stats.get(team.pk, {})
        resolved = row.get("resolved", 0)
        met = row.get("met", 0)
        team_qs = base_qs.filter(support_team_id=team.pk)
        results.append(
            {
                "team": team,
                "total": row.get("total", 0),
                "open_count": row.get("open_count", 0),
                "unassigned": row.get("unassigned", 0),
                "critical": row.get("critical", 0),
                "resolved": resolved,
                "breached": row.get("breached", 0),
                "compliance_pct": round((met / resolved) * 100, 1) if resolved else 100.0,
                "avg_ack_minutes": _safe_avg_minutes(team_qs, "created_at", "acknowledged_at"),
                "avg_resolution_minutes": _safe_avg_minutes(team_qs, "created_at", "resolved_at"),
                "agent_count": User.objects.filter(
                    support_team=team,
                    is_active=True,
                    role__in=[Role.AGENT, Role.TEAM_LEAD],
                ).count(),
            }
        )
    return results


def get_agent_workload(users_qs=None, incidents_qs=None) -> list[dict]:
    """Compute active workload, SLA risk, and capacity percentage per agent/team lead."""
    now = timezone.now()
    staff_qs = (
        users_qs
        if users_qs is not None
        else User.objects.filter(
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
        ).select_related("support_team")
    )
    base_qs = incidents_qs if incidents_qs is not None else Incident.objects.all()

    stats = {
        row["assignee_id"]: row
        for row in base_qs.filter(assignee__isnull=False)
        .values("assignee_id")
        .annotate(
            open_count=Count("id", filter=Q(status__in=OPEN_STATUSES)),
            in_progress=Count("id", filter=Q(status=Status.IN_PROGRESS)),
            pending_user=Count("id", filter=Q(status=Status.PENDING_USER)),
            critical=Count("id", filter=Q(status__in=OPEN_STATUSES, priority=Priority.CRITICAL)),
            breached=Count(
                "id",
                filter=Q(status__in=OPEN_STATUSES)
                & (Q(sla_resolution_breached=True) | resolution_overdue_q(now)),
            ),
            resolved_total=Count("id", filter=Q(status__in=[Status.RESOLVED, Status.CLOSED])),
        )
    }

    workload = []
    for agent in staff_qs.order_by("support_team__name", "username"):
        row = stats.get(agent.pk, {})
        open_count = row.get("open_count", 0)
        capacity = max(1, agent.max_active_tickets or 10)
        load_pct = min(100, round((open_count / capacity) * 100))

        if load_pct >= 90:
            load_label, load_css = "Overloaded", "load-high"
        elif load_pct >= 65:
            load_label, load_css = "Heavy", "load-warn"
        elif load_pct >= 30:
            load_label, load_css = "Moderate", "load-mid"
        else:
            load_label, load_css = "Available", "load-low"

        agent_qs = base_qs.filter(assignee_id=agent.pk)
        workload.append(
            {
                "agent": agent,
                "open_count": open_count,
                "in_progress": row.get("in_progress", 0),
                "pending_user": row.get("pending_user", 0),
                "critical": row.get("critical", 0),
                "breached": row.get("breached", 0),
                "resolved_total": row.get("resolved_total", 0),
                "capacity": capacity,
                "load_pct": load_pct,
                "load_label": load_label,
                "load_css": load_css,
                "avg_resolution_minutes": _safe_avg_minutes(agent_qs, "created_at", "resolved_at"),
            }
        )
    return workload


def get_recent_activity(incidents_qs, *, include_internal: bool = False, limit: int = 12):
    logs = (
        AuditLog.objects.filter(incident__in=incidents_qs)
        .select_related("incident", "actor")
        .order_by("-created_at")
    )
    if not include_internal:
        logs = logs.filter(is_internal=False)
    return list(logs[:limit])
