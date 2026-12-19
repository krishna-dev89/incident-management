from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from accounts.models import Role, SupportTeam
from .forms import IncidentCreateForm, IncidentCommentForm
from .incidents import (
    add_comment,
    assign_incident,
    change_incident_status,
    close_incident,
    create_incident,
    resolve_incident,
)
from .models import Incident, Priority, Status


STAFF_ROLES = {Role.AGENT, Role.TEAM_LEAD, Role.ADMIN}


def is_staff(user):
    return user.is_superuser or user.role in STAFF_ROLES


def visible_incidents(user):
    incidents = Incident.objects.select_related("reporter", "assignee", "support_team")
    if is_staff(user):
        return incidents
    return incidents.filter(reporter=user)


@login_required
def incident_list(request):
    queryset = visible_incidents(request.user).order_by("-created_at")

    status_filter = request.GET.get("status", "")
    priority_filter = request.GET.get("priority", "")
    search_filter = request.GET.get("search", "").strip()

    if search_filter:
        queryset = queryset.filter(
            title__icontains=search_filter
        ) | queryset.filter(
            ticket_key__icontains=search_filter
        )

    if status_filter in Status.values:
        queryset = queryset.filter(status=status_filter)
    if priority_filter in Priority.values:
        queryset = queryset.filter(priority=priority_filter)

    return render(request, "incidents/incident_list.html", {
        "incidents": queryset,
        "status_choices": Status.choices,
        "priority_choices": Priority.choices,
        "selected_status": status_filter,
        "selected_priority": priority_filter,
        "search_filter": search_filter,
        "total_count": visible_incidents(request.user).count(),
        "open_count": visible_incidents(request.user).exclude(status__in=[Status.RESOLVED, Status.CLOSED]).count(),
        "critical_count": visible_incidents(request.user).filter(priority=Priority.CRITICAL).exclude(status=Status.CLOSED).count(),
    })


@login_required
def incident_create(request):
    if request.method == "POST":
        form = IncidentCreateForm(request.POST)
        if form.is_valid():
            incident = create_incident(
                reporter=request.user,
                title=form.cleaned_data["title"],
                description=form.cleaned_data["description"],
                priority=form.cleaned_data["priority"],
                support_team=form.cleaned_data["support_team"],
            )
            messages.success(request, f"Incident {incident.ticket_key} created.")
            return redirect("incident_detail", pk=incident.pk)
    else:
        form = IncidentCreateForm()

    return render(request, "incidents/incident_form.html", {"form": form})


@login_required
def incident_detail(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    comments = incident.comments.select_related("author")

    if not is_staff(request.user):
        comments = comments.filter(is_internal=False)

    user_model = get_user_model()
    assignees = user_model.objects.filter(role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN])

    return render(request, "incidents/incident_detail.html", {
        "incident": incident,
        "comments": comments,
        "comment_form": IncidentCommentForm(),
        "status_choices": Status.choices,
        "assignees": assignees,
        "support_teams": SupportTeam.objects.filter(is_active=True),
        "can_manage": is_staff(request.user),
    })


@login_required
def incident_status_update(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    if not is_staff(request.user) or request.method != "POST":
        messages.error(request, "You do not have permission to change this incident's status.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        change_incident_status(incident, request.POST.get("status", ""), actor=request.user)
        messages.success(request, "Incident status updated.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
def incident_resolve(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    if not is_staff(request.user) or request.method != "POST":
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
def incident_close(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    if not is_staff(request.user) or request.method != "POST":
        messages.error(request, "You do not have permission to close this incident.")
        return redirect("incident_detail", pk=incident.pk)

    try:
        close_incident(incident, actor=request.user)
        messages.success(request, "Incident closed.")
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))

    return redirect("incident_detail", pk=incident.pk)


@login_required
def incident_assign(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    if not is_staff(request.user) or request.method != "POST":
        messages.error(request, "You do not have permission to assign this incident.")
        return redirect("incident_detail", pk=incident.pk)

    user_model = get_user_model()
    assignee = user_model.objects.filter(pk=request.POST.get("assignee")).first()
    team = SupportTeam.objects.filter(pk=request.POST.get("support_team")).first()
    assign_incident(incident, assignee=assignee, support_team=team, actor=request.user)
    messages.success(request, "Incident assignment updated.")
    return redirect("incident_detail", pk=incident.pk)


@login_required
def incident_comment(request, pk):
    incident = get_object_or_404(visible_incidents(request.user), pk=pk)
    if request.method != "POST":
        return redirect("incident_detail", pk=incident.pk)

    form = IncidentCommentForm(request.POST)
    if form.is_valid():
        is_internal = form.cleaned_data["is_internal"] and is_staff(request.user)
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
