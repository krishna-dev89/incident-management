from django.db.models import Q

from accounts.models import Role
from .models import Incident

STAFF_ROLES = {Role.AGENT, Role.TEAM_LEAD, Role.ADMIN}


def is_admin(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.role == Role.ADMIN)


def is_team_lead(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.role == Role.TEAM_LEAD)


def is_agent(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.role == Role.AGENT)


def is_staff(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.role in STAFF_ROLES)


def visible_incidents(user):
    """Return the incident queryset visible to the given user based on RBAC and team scope."""
    qs = Incident.objects.select_related("reporter", "assignee", "support_team", "service")
    if not user or not user.is_authenticated or not user.is_active:
        return qs.none()

    if is_admin(user):
        return qs

    if is_team_lead(user):
        if user.support_team_id:
            return qs.filter(
                Q(support_team_id=user.support_team_id)
                | Q(assignee_id=user.pk)
                | Q(reporter_id=user.pk)
                | Q(support_team__isnull=True, assignee__isnull=True)
            )
        return qs

    if is_agent(user):
        if user.support_team_id:
            return qs.filter(
                Q(assignee_id=user.pk)
                | Q(support_team_id=user.support_team_id)
                | Q(reporter_id=user.pk)
                | Q(support_team__isnull=True, assignee__isnull=True)
            )
        return qs.filter(
            Q(assignee_id=user.pk)
            | Q(reporter_id=user.pk)
            | Q(support_team__isnull=True, assignee__isnull=True)
        )

    # End users see only their own reported incidents
    return qs.filter(reporter_id=user.pk)


def can_view_incident(user, incident: Incident) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if is_admin(user):
        return True
    if incident.reporter_id == user.pk or incident.assignee_id == user.pk:
        return True
    if is_team_lead(user):
        if not user.support_team_id:
            return True
        if incident.support_team_id == user.support_team_id:
            return True
        if incident.support_team_id is None and incident.assignee_id is None:
            return True
    if is_agent(user):
        if user.support_team_id and incident.support_team_id == user.support_team_id:
            return True
        if incident.support_team_id is None and incident.assignee_id is None:
            return True
    return False


def can_manage_incident(user, incident: Incident) -> bool:
    """Determine whether the user may update status, acknowledge, resolve, close, or add internal notes."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if is_admin(user):
        return True

    if is_team_lead(user):
        if not user.support_team_id:
            return True
        return (
            incident.support_team_id == user.support_team_id
            or incident.assignee_id == user.pk
            or (incident.support_team_id is None and incident.assignee_id is None)
        )

    if is_agent(user):
        # Agents can manage their own assigned tickets, unassigned tickets in their team, or unrouted triage tickets
        if incident.assignee_id == user.pk:
            return True
        if incident.assignee_id is None:
            if incident.support_team_id is None:
                return True
            if user.support_team_id and incident.support_team_id == user.support_team_id:
                return True
        return False

    return False


def can_assign_incident(user, incident: Incident) -> bool:
    """Determine whether the user may change assignee or support team."""
    return can_manage_incident(user, incident)


def can_assign_target(user, target_assignee=None, target_team=None) -> bool:
    """Enforce team boundaries when reassigning an incident."""
    if is_admin(user):
        return True
    if is_team_lead(user):
        # Team leads can route to another team or assign within their team
        if target_assignee is None:
            return True
        if not user.support_team_id:
            return True
        if target_team is not None and target_team.pk != user.support_team_id:
            return target_assignee.support_team_id == target_team.pk or target_assignee.role == Role.ADMIN
        return target_assignee.support_team_id == user.support_team_id or target_assignee.pk == user.pk
    if is_agent(user):
        # Agents may claim for themselves, unassign themselves, or hand off to a teammate in the same team
        if target_assignee is None or target_assignee.pk == user.pk:
            return True
        if user.support_team_id and target_assignee.support_team_id == user.support_team_id:
            return True
        return target_assignee.support_team_id is None and not user.support_team_id
    return False


def can_view_internal(user, incident: Incident) -> bool:
    """Internal comments, attachments, and audit entries are strictly hidden from End Users."""
    if not is_staff(user):
        return False
    return can_view_incident(user, incident)


def can_reopen_incident(user, incident: Incident) -> bool:
    if can_manage_incident(user, incident):
        return True
    # Reporters may request reopening of their own RESOLVED incident with a reason
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and incident.reporter_id == user.pk
        and incident.status == "RESOLVED"
    )


def can_escalate_incident(user, incident: Incident) -> bool:
    return can_manage_incident(user, incident)


def can_upload_attachment(user, incident: Incident) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if incident.status == "CLOSED":
        return is_admin(user)
    return can_manage_incident(user, incident) or incident.reporter_id == user.pk


def can_delete_attachment(user, attachment) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if is_admin(user):
        return True
    if is_team_lead(user) and can_manage_incident(user, attachment.incident):
        return True
    return attachment.uploaded_by_id == user.pk and attachment.incident.status != "CLOSED"


def assignable_users_for(user, incident: Incident):
    """Return the active staff queryset the given user is allowed to assign this incident to."""
    from accounts.models import User

    base = User.objects.filter(
        is_active=True,
        role__in=[Role.AGENT, Role.TEAM_LEAD, Role.ADMIN],
    ).select_related("support_team").order_by("username")

    if is_admin(user):
        return base
    if is_team_lead(user):
        if user.support_team_id:
            return base.filter(
                Q(support_team_id=user.support_team_id)
                | Q(pk=user.pk)
                | Q(role=Role.TEAM_LEAD)
            )
        return base
    if is_agent(user):
        if user.support_team_id:
            return base.filter(Q(pk=user.pk) | Q(support_team_id=user.support_team_id))
        return base.filter(pk=user.pk)
    return base.none()


def manageable_teams_for(user):
    from accounts.models import SupportTeam

    qs = SupportTeam.objects.filter(is_active=True).order_by("name")
    if is_admin(user):
        return qs
    if is_team_lead(user) and user.support_team_id:
        return qs.filter(pk=user.support_team_id)
    if is_agent(user) and user.support_team_id:
        return qs.filter(pk=user.support_team_id)
    if is_staff(user):
        return qs
    return qs.none()
