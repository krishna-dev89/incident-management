from datetime import datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role, SupportTeam
from .analytics import (
    OPEN_STATUSES,
    get_agent_workload,
    get_dashboard_summary,
    get_priority_distribution,
    get_priority_sla_breakdown,
    get_recent_activity,
    get_service_distribution,
    get_sla_summary,
    get_status_distribution,
    get_team_performance,
    get_volume_series,
)
from .forms import (
    IncidentAttachmentForm,
    IncidentCommentForm,
    IncidentCreateForm,
    IncidentEditForm,
)
from .incidents import (
    ALLOWED_TRANSITIONS,
    acknowledge_incident,
    add_attachment,
    add_comment,
    assign_incident,
    change_incident_status,
    close_incident,
    create_incident,
    delete_attachment,
    reopen_incident,
    resolve_incident,
)
from .models import AuditLog, Incident, IncidentAttachment, Priority, Service, Status
from .permissions import (
    assignable_users_for,
    can_assign_incident,
    can_assign_target,
    can_delete_attachment,
    can_escalate_incident,
    can_manage_incident,
    can_reopen_incident,
    can_upload_attachment,
    can_view_incident,
    can_view_internal,
    is_admin,
    is_staff,
    is_team_lead,
    manageable_teams_for,
    visible_incidents,
)
from .sla import apply_sla_policy, escalate_incident, get_sla_status, resolution_overdue_q

PRIORITY_RANK = Case(
    When(priority=Priority.CRITICAL, then=Value(4)),
    When(priority=Priority.HIGH, then=Value(3)),
    When(priority=Priority.MEDIUM, then=Value(2)),
    When(priority=Priority.LOW, then=Value(1)),
    default=Value(0),
    output_field=IntegerField(),
)

SORT_OPTIONS = [
    ("newest", "Newest first"),
    ("oldest", "Oldest first"),
    ("updated", "Recently updated"),
    ("priority_desc", "Priority (high → low)"),
    ("priority_asc", "Priority (low → high)"),
    ("sla_due", "SLA deadline soonest"),
    ("ticket_key", "Ticket key"),
]


def _apply_sort(queryset, sort_key: str):
    if sort_key == "oldest":
        return queryset.order_by("created_at", "id")
    if sort_key == "updated":
        return queryset.order_by("-updated_at", "-id")
    if sort_key == "priority_desc":
        return queryset.annotate(priority_rank=PRIORITY_RANK).order_by("-priority_rank", "-created_at")
    if sort_key == "priority_asc":
        return queryset.annotate(priority_rank=PRIORITY_RANK).order_by("priority_rank", "-created_at")
    if sort_key == "sla_due":
        return queryset.order_by("resolution_due_at", "-created_at")
    if sort_key == "ticket_key":
        return queryset.order_by("ticket_key")
    return queryset.order_by("-created_at", "-id")


@login_required
def incident_list(request):
    now = timezone.now()
    base_qs = visible_incidents(request.user)
    filtered_qs = base_qs

    status_filter = request.GET.get("status", "").strip()
    priority_filter = request.GET.get("priority", "").strip()
    service_filter = request.GET.get("service", "").strip()
    team_filter = request.GET.get("team", "").strip()
    assignee_filter = request.GET.get("assignee", "").strip()
    sla_filter = request.GET.get("sla", "").strip()
    sort_key = request.GET.get("sort", "newest").strip()
    search_filter = request.GET.get("search", "").strip()

    if search_filter:
        filtered_qs = filtered_qs.filter(
            Q(title__icontains=search_filter)
            | Q(ticket_key__icontains=search_filter)
            | Q(description__icontains=search_filter)
            | Q(reporter__username__icontains=search_filter)
            | Q(assignee__username__icontains=search_filter)
            | Q(service__name__icontains=search_filter)
        )

    if status_filter in Status.values:
        filtered_qs = filtered_qs.filter(status=status_filter)
    elif status_filter == "OPEN":
        filtered_qs = filtered_qs.filter(status__in=OPEN_STATUSES)

    if priority_filter in Priority.values:
        filtered_qs = filtered_qs.filter(priority=priority_filter)

    if service_filter.isdigit():
        filtered_qs = filtered_qs.filter(service_id=int(service_filter))

    if team_filter.isdigit():
        filtered_qs = filtered_qs.filter(support_team_id=int(team_filter))

    if assignee_filter == "unassigned":
        filtered_qs = filtered_qs.filter(assignee__isnull=True)
    elif assignee_filter == "me":
        filtered_qs = filtered_qs.filter(assignee_id=request.user.pk)
    elif assignee_filter.isdigit():
        filtered_qs = filtered_qs.filter(assignee_id=int(assignee_filter))

    if sla_filter == "breached":
        filtered_qs = filtered_qs.filter(
            Q(status__in=OPEN_STATUSES)
            & (
                Q(sla_resolution_breached=True)
                | resolution_overdue_q(now)
                | (Q(acknowledged_at__isnull=True) & (Q(sla_response_breached=True) | Q(response_due_at__lt=now)))
            )
        )
    elif sla_filter == "escalated":
        filtered_qs = filtered_qs.filter(escalation_level__gt=0)
    elif sla_filter == "met":
        filtered_qs = filtered_qs.filter(
            status__in=[Status.RESOLVED, Status.CLOSED],
            sla_resolution_breached=False,
        )

    valid_sort_keys = {key for key, _ in SORT_OPTIONS}
    if sort_key not in valid_sort_keys:
        sort_key = "newest"
    filtered_qs = _apply_sort(filtered_qs, sort_key)

    paginator = Paginator(filtered_qs, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    # Annotate SLA badge metadata only for current page rows
    page_incidents = []
    for inc in page_obj.object_list:
        inc.sla_info = get_sla_status(inc, now=now)
        page_incidents.append(inc)

    # Preserve active query parameters for pagination links
    query_params = request.GET.copy()
    query_params.pop("page", None)
    query_string = query_params.urlencode()

    # Dashboard analytics
    summary = get_dashboard_summary(base_qs, now=now)
    volume_series = get_volume_series(base_qs, days=14, now=now)
    service_distribution = get_service_distribution(base_qs, limit=6)
    status_distribution = get_status_distribution(base_qs)
    sla_summary = get_sla_summary(base_qs, now=now)
    recent_activity = get_recent_activity(
        base_qs,
        include_internal=is_staff(request.user),
        limit=8,
    )

    user_model = get_user_model()
    filter_assignees = (
        user_model.objects.filter(
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
        ).order_by("username")
        if is_staff(request.user)
        else user_model.objects.none()
    )

    return render(
        request,
        "incidents/incident_list.html",
        {
            "incidents": page_incidents,
            "page_obj": page_obj,
            "query_string": query_string,
            "total_count": summary["total_count"],
            "open_count": summary["open_count"],
            "critical_count": summary["critical_count"],
            "summary": summary,
            "volume_series": volume_series,
            "service_distribution": service_distribution,
            "status_distribution": status_distribution,
            "sla_summary": sla_summary,
            "recent_activity": recent_activity,
            "status_choices": Status.choices,
            "priority_choices": Priority.choices,
            "sort_options": SORT_OPTIONS,
            "services": Service.objects.filter(is_active=True),
            "support_teams": SupportTeam.objects.filter(is_active=True),
            "filter_assignees": filter_assignees,
            "selected_status": status_filter,
            "selected_priority": priority_filter,
            "selected_service": service_filter,
            "selected_team": team_filter,
            "selected_assignee": assignee_filter,
            "selected_sla": sla_filter,
            "selected_sort": sort_key,
            "search_filter": search_filter,
            "has_filters": any(
                [
                    status_filter,
                    priority_filter,
                    service_filter,
                    team_filter,
                    assignee_filter,
                    sla_filter,
                    search_filter,
                    sort_key != "newest",
                ]
            ),
            "is_staff_user": is_staff(request.user),
        },
    )


@login_required
def incident_create(request):
    if request.method == "POST":
        form = IncidentCreateForm(request.POST)
        if form.is_valid():
            try:
                incident = create_incident(
                    reporter=request.user,
                    title=form.cleaned_data["title"],
                    description=form.cleaned_data["description"],
                    priority=form.cleaned_data["priority"],
                    service=form.cleaned_data["service"],
                    support_team=form.cleaned_data["support_team"],
                )
                # Handle optional initial attachment uploaded on create form
                uploaded_file = request.FILES.get("initial_attachment")
                if uploaded_file:
                    try:
                        add_attachment(
                            incident,
                            uploaded_by=request.user,
                            uploaded_file=uploaded_file,
                        )
                    except ValidationError as error:
                        messages.warning(
                            request,
                            f"Incident created, but attachment was rejected: {'; '.join(error.messages)}",
                        )
                messages.success(request, f"Incident {incident.ticket_key} created.")
                return redirect("incident_detail", pk=incident.pk)
            except ValidationError as error:
                messages.error(request, "; ".join(error.messages))
    else:
        form = IncidentCreateForm()

    return render(
        request,
        "incidents/incident_form.html",
        {"form": form, "mode": "create"},
    )


@login_required
def incident_detail(request, pk):
    incident = get_object_or_404(
        Incident.objects.select_related("reporter", "assignee", "support_team", "service"),
        pk=pk,
    )
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")

    show_internal = can_view_internal(request.user, incident)
    comments = incident.comments.select_related("author")
    attachments = incident.attachments.select_related("uploaded_by")
    audit_logs = incident.audit_logs.select_related("actor")
    if not show_internal:
        comments = comments.filter(is_internal=False)
        attachments = attachments.filter(is_internal=False)
        audit_logs = audit_logs.filter(is_internal=False)

    manage_allowed = can_manage_incident(request.user, incident)
    assign_allowed = can_assign_incident(request.user, incident)
    allowed_next = ALLOWED_TRANSITIONS.get(incident.status, set())
    valid_status_choices = [
        (val, label)
        for val, label in Status.choices
        if val == incident.status or val in allowed_next
    ]
    # Allow editing if staff manages it or reporter while NEW
    can_edit = manage_allowed or (incident.reporter_id == request.user.pk and incident.status == Status.NEW)

    sla_info = get_sla_status(incident)

    return render(
        request,
        "incidents/incident_detail.html",
        {
            "incident": incident,
            "sla_info": sla_info,
            "comments": comments,
            "attachments": attachments,
            "audit_logs": audit_logs[:30],
            "escalation_events": incident.escalation_events.select_related("rule", "triggered_by") if show_internal else [],
            "comment_form": IncidentCommentForm(),
            "attachment_form": IncidentAttachmentForm(),
            "status_choices": valid_status_choices,
            "assignees": assignable_users_for(request.user, incident) if assign_allowed else [],
            "support_teams": SupportTeam.objects.filter(is_active=True),
            "can_manage": manage_allowed,
            "can_assign": assign_allowed,
            "can_edit": can_edit,
            "can_reopen": can_reopen_incident(request.user, incident) and incident.status in {Status.RESOLVED, Status.CLOSED},
            "can_escalate": can_escalate_incident(request.user, incident) and incident.status != Status.CLOSED,
            "can_upload": can_upload_attachment(request.user, incident),
            "show_internal": show_internal,
            "can_resolve": manage_allowed and incident.status in {Status.TRIAGED, Status.IN_PROGRESS, Status.PENDING_USER},
            "can_close": manage_allowed and incident.status == Status.RESOLVED,
            "can_acknowledge": manage_allowed and incident.acknowledged_at is None,
        },
    )


@login_required
@transaction.atomic
def incident_edit(request, pk):
    # The form saves the whole row, so hold the lock to avoid overwriting a concurrent change.
    queryset = Incident.objects.select_for_update() if request.method == "POST" else Incident.objects
    incident = get_object_or_404(queryset, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")

    allowed = can_manage_incident(request.user, incident) or (
        incident.reporter_id == request.user.pk and incident.status == Status.NEW
    )
    if not allowed:
        messages.error(request, "You do not have permission to edit this incident.")
        return redirect("incident_detail", pk=incident.pk)

    if request.method == "POST":
        old_values = {
            "title": incident.title,
            "priority": incident.priority,
            "service": incident.service.name if incident.service else "Uncategorized",
        }
        form = IncidentEditForm(request.POST, instance=incident)
        if form.is_valid():
            updated = form.save()
            if updated.priority != old_values["priority"] and updated.is_open:
                apply_sla_policy(updated)
            for field, old_val in old_values.items():
                new_val = (
                    updated.service.name if field == "service" and updated.service
                    else ("Uncategorized" if field == "service" else getattr(updated, field))
                )
                if str(old_val) != str(new_val):
                    AuditLog.objects.create(
                        incident=updated,
                        actor=request.user,
                        field_name=field,
                        old_value=str(old_val)[:255],
                        new_value=str(new_val)[:255],
                    )
            messages.success(request, "Incident updated.")
            return redirect("incident_detail", pk=incident.pk)
    else:
        form = IncidentEditForm(instance=incident)

    return render(
        request,
        "incidents/incident_form.html",
        {"form": form, "incident": incident, "mode": "edit"},
    )


@login_required
@require_POST
def incident_acknowledge(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_manage_incident(request.user, incident):
        messages.error(request, "You do not have permission to acknowledge this incident.")
        return redirect("incident_detail", pk=incident.pk)

    acknowledge_incident(incident, actor=request.user)
    messages.success(request, "Incident acknowledged.")
    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_status_update(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_manage_incident(request.user, incident):
        messages.error(request, "You do not have permission to change this incident's status.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        change_incident_status(incident, request.POST.get("status", ""), actor=request.user)
        messages.success(request, "Incident status updated.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_resolve(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_manage_incident(request.user, incident):
        messages.error(request, "You do not have permission to resolve this incident.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        resolve_incident(
            incident,
            resolution_note=request.POST.get("resolution_note", ""),
            actor=request.user,
        )
        messages.success(request, "Incident resolved.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_close(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_manage_incident(request.user, incident):
        messages.error(request, "You do not have permission to close this incident.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        close_incident(incident, actor=request.user)
        messages.success(request, "Incident closed.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_reopen(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_reopen_incident(request.user, incident):
        messages.error(request, "You do not have permission to reopen this incident.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        reopen_incident(
            incident,
            reason=request.POST.get("reopen_reason", ""),
            actor=request.user,
        )
        messages.success(request, "Incident reopened and moved to In progress.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_assign(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_assign_incident(request.user, incident):
        messages.error(request, "You do not have permission to assign this incident.")
        return redirect("incident_detail", pk=incident.pk)

    user_model = get_user_model()
    assignee_id = request.POST.get("assignee", "").strip()
    team_id = request.POST.get("support_team", "").strip()

    assignee = None
    if assignee_id:
        if not assignee_id.isdigit():
            messages.error(request, "Invalid assignee selection.")
            return redirect("incident_detail", pk=incident.pk)
        assignee = user_model.objects.filter(
            pk=int(assignee_id),
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
        ).first()
        if assignee is None:
            messages.error(request, "Selected assignee is not an active staff member.")
            return redirect("incident_detail", pk=incident.pk)

    team = None
    if team_id:
        if not team_id.isdigit():
            messages.error(request, "Invalid support team selection.")
            return redirect("incident_detail", pk=incident.pk)
        team = SupportTeam.objects.filter(pk=int(team_id), is_active=True).first()
        if team is None:
            messages.error(request, "Selected support team is not active.")
            return redirect("incident_detail", pk=incident.pk)

    if not can_assign_target(request.user, target_assignee=assignee, target_team=team):
        messages.error(request, "You do not have permission to assign outside your support team.")
        return redirect("incident_detail", pk=incident.pk)

    assign_incident(incident, assignee=assignee, support_team=team, actor=request.user)
    messages.success(request, "Incident assignment updated.")
    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_escalate(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_escalate_incident(request.user, incident):
        messages.error(request, "You do not have permission to escalate this incident.")
        return redirect("incident_detail", pk=incident.pk)

    bump_priority = request.POST.get("bump_priority") == "on"
    try:
        escalate_incident(
            incident,
            reason=request.POST.get("escalation_reason", ""),
            actor=request.user,
            bump_priority=bump_priority,
            to_team_lead=True,
            to_admins=True,
            to_assignee=True,
        )
        messages.success(request, f"Incident escalated to Level {incident.escalation_level}.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_comment(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")

    form = IncidentCommentForm(request.POST)
    if form.is_valid():
        is_internal = bool(form.cleaned_data["is_internal"]) and can_manage_incident(request.user, incident)
        try:
            add_comment(
                incident,
                author=request.user,
                body=form.cleaned_data["body"],
                is_internal=is_internal,
            )
            messages.success(request, "Comment added.")
        except ValidationError as error:
            messages.error(request, "; ".join(error.messages))
    else:
        messages.error(request, "Please enter a valid comment.")

    return redirect("incident_detail", pk=incident.pk)


@login_required
@require_POST
def incident_attachment_upload(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")
    if not can_upload_attachment(request.user, incident):
        messages.error(request, "You do not have permission to attach files to this incident.")
        return redirect("incident_detail", pk=incident.pk)

    uploaded_file = request.FILES.get("file")
    if not uploaded_file:
        messages.error(request, "Please choose a file to upload.")
        return redirect("incident_detail", pk=incident.pk)

    is_internal = request.POST.get("is_internal") == "on" and can_manage_incident(request.user, incident)
    try:
        attachment = add_attachment(
            incident,
            uploaded_by=request.user,
            uploaded_file=uploaded_file,
            is_internal=is_internal,
        )
        messages.success(request, f"Attached {attachment.original_filename}.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
def incident_attachment_download(request, pk, attachment_id):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")

    attachment = get_object_or_404(IncidentAttachment, pk=attachment_id, incident=incident)
    if attachment.is_internal and not can_view_internal(request.user, incident):
        return HttpResponseForbidden("You do not have permission to access this attachment.")

    if not attachment.file or not attachment.file.storage.exists(attachment.file.name):
        raise Http404("Attachment file is unavailable.")

    response = FileResponse(
        attachment.file.open("rb"),
        as_attachment=True,
        filename=attachment.original_filename,
        content_type=attachment.content_type or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_POST
def incident_attachment_delete(request, pk, attachment_id):
    incident = get_object_or_404(Incident, pk=pk)
    if not can_view_incident(request.user, incident):
        raise Http404("Incident not found.")

    attachment = get_object_or_404(IncidentAttachment, pk=attachment_id, incident=incident)
    if not can_delete_attachment(request.user, attachment):
        messages.error(request, "You do not have permission to remove this attachment.")
        return redirect("incident_detail", pk=incident.pk)

    delete_attachment(attachment, actor=request.user)
    messages.success(request, "Attachment removed.")
    return redirect("incident_detail", pk=incident.pk)


@login_required
def performance_dashboard(request):
    if not is_staff(request.user):
        messages.error(request, "Performance analytics are available to service desk staff only.")
        return redirect("incident_list")

    raw_days = request.GET.get("days", "30").strip()
    days = int(raw_days) if raw_days in {"7", "14", "30", "90"} else 30

    now = timezone.now()
    cutoff = now - timedelta(days=days)
    base_qs = visible_incidents(request.user)
    period_qs = base_qs.filter(created_at__gte=cutoff)

    summary = get_dashboard_summary(period_qs, now=now)
    sla_summary = get_sla_summary(period_qs, now=now)
    volume_series = get_volume_series(base_qs, days=min(days, 30), now=now)
    status_distribution = get_status_distribution(period_qs)
    priority_distribution = get_priority_distribution(period_qs)
    priority_sla = get_priority_sla_breakdown(period_qs)
    service_distribution = get_service_distribution(period_qs, limit=10)

    teams_qs = manageable_teams_for(request.user)
    team_performance = get_team_performance(teams_qs=teams_qs, incidents_qs=period_qs)

    user_model = get_user_model()
    if is_admin(request.user):
        staff_qs = user_model.objects.filter(
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
        ).select_related("support_team")
    elif is_team_lead(request.user) and request.user.support_team_id:
        staff_qs = user_model.objects.filter(
            is_active=True,
            support_team_id=request.user.support_team_id,
            role__in=[Role.AGENT, Role.TEAM_LEAD],
        ).select_related("support_team")
    else:
        staff_qs = user_model.objects.filter(pk=request.user.pk).select_related("support_team")

    agent_workload = get_agent_workload(users_qs=staff_qs, incidents_qs=base_qs)

    return render(
        request,
        "incidents/performance.html",
        {
            "days": days,
            "day_options": [7, 14, 30, 90],
            "summary": summary,
            "sla_summary": sla_summary,
            "volume_series": volume_series,
            "status_distribution": status_distribution,
            "priority_distribution": priority_distribution,
            "priority_sla": priority_sla,
            "service_distribution": service_distribution,
            "team_performance": team_performance,
            "agent_workload": agent_workload,
            "generated_at": datetime.now(tz=timezone.get_current_timezone()),
        },
    )


@login_required
def team_workload(request):
    if not is_staff(request.user):
        messages.error(request, "Team workload is available to service desk staff only.")
        return redirect("incident_list")

    base_qs = visible_incidents(request.user)
    teams_qs = manageable_teams_for(request.user)
    team_performance = get_team_performance(teams_qs=teams_qs, incidents_qs=base_qs)

    user_model = get_user_model()
    if is_admin(request.user):
        staff_qs = user_model.objects.filter(
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
        ).select_related("support_team")
    elif request.user.support_team_id:
        staff_qs = user_model.objects.filter(
            is_active=True,
            support_team_id=request.user.support_team_id,
            role__in=[Role.AGENT, Role.TEAM_LEAD],
        ).select_related("support_team")
    else:
        staff_qs = user_model.objects.filter(
            is_active=True,
            role__in=[Role.AGENT, Role.TEAM_LEAD],
        ).select_related("support_team")

    agent_workload = get_agent_workload(users_qs=staff_qs, incidents_qs=base_qs)
    services = Service.objects.filter(is_active=True).select_related("default_support_team")

    return render(
        request,
        "incidents/teams.html",
        {
            "team_performance": team_performance,
            "agent_workload": agent_workload,
            "services": services,
            "is_admin_user": is_admin(request.user),
        },
    )
