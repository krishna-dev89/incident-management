from django.contrib import admin

from config.admin import AdminPermissionMixin, service_desk_admin_site
from .models import (
    AuditLog,
    EscalationEvent,
    EscalationRule,
    Incident,
    IncidentAttachment,
    IncidentComment,
    NotificationLog,
    Service,
    SLAPolicy,
)


class ServiceAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("name", "slug", "default_support_team", "is_active")
    list_filter = ("is_active", "default_support_team")
    search_fields = ("name", "slug", "description")
    prepopulated_fields = {"slug": ("name",)}


class SLAPolicyAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = (
        "priority",
        "response_time_minutes",
        "resolution_time_minutes",
        "warning_threshold_percent",
        "is_active",
    )
    list_filter = ("is_active",)


class EscalationRuleAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = (
        "name",
        "priority",
        "trigger_type",
        "threshold_minutes",
        "escalate_to_team_lead",
        "escalate_to_admins",
        "bump_priority",
        "is_active",
    )
    list_filter = ("trigger_type", "priority", "is_active")
    search_fields = ("name",)


class IncidentAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = (
        "ticket_key",
        "title",
        "service",
        "status",
        "priority",
        "support_team",
        "assignee",
        "escalation_level",
        "sla_resolution_breached",
        "created_at",
    )
    list_filter = (
        "status",
        "priority",
        "support_team",
        "service",
        "sla_response_breached",
        "sla_resolution_breached",
    )
    search_fields = ("ticket_key", "title", "description", "reporter__username", "assignee__username")
    readonly_fields = (
        "ticket_key",
        "created_at",
        "updated_at",
        "acknowledged_at",
        "assigned_at",
        "resolved_at",
        "closed_at",
        "reopened_at",
        "escalated_at",
        "sla_paused_at",
        "sla_paused_duration",
        # Changed through the app, which enforces the workflow rules and SLA deadlines.
        "status",
    )

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "priority") if obj else fields


class IncidentCommentAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("incident", "author", "is_internal", "created_at")
    list_filter = ("is_internal", "created_at")
    search_fields = ("incident__ticket_key", "body", "author__username")


class IncidentAttachmentAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("original_filename", "incident", "uploaded_by", "file_size", "is_internal", "created_at")
    list_filter = ("is_internal", "content_type")
    search_fields = ("original_filename", "incident__ticket_key")


class AuditLogAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("incident", "field_name", "old_value", "new_value", "actor", "is_internal", "created_at")
    list_filter = ("field_name", "is_internal", "created_at")
    search_fields = ("incident__ticket_key", "old_value", "new_value", "actor__username")
    readonly_fields = ("incident", "actor", "field_name", "old_value", "new_value", "is_internal", "created_at")


class EscalationEventAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("incident", "trigger_type", "escalation_level", "reason", "triggered_by", "created_at")
    list_filter = ("trigger_type", "escalation_level")
    search_fields = ("incident__ticket_key", "reason")


class NotificationLogAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("event_type", "incident", "recipient_email", "status", "created_at")
    list_filter = ("event_type", "status", "created_at")
    search_fields = ("recipient_email", "subject", "incident__ticket_key")
    readonly_fields = ("incident", "event_type", "recipient_email", "subject", "status", "error_message", "created_at")


service_desk_admin_site.register(Service, ServiceAdmin)
service_desk_admin_site.register(SLAPolicy, SLAPolicyAdmin)
service_desk_admin_site.register(EscalationRule, EscalationRuleAdmin)
service_desk_admin_site.register(Incident, IncidentAdmin)
service_desk_admin_site.register(IncidentComment, IncidentCommentAdmin)
service_desk_admin_site.register(IncidentAttachment, IncidentAttachmentAdmin)
service_desk_admin_site.register(AuditLog, AuditLogAdmin)
service_desk_admin_site.register(EscalationEvent, EscalationEventAdmin)
service_desk_admin_site.register(NotificationLog, NotificationLogAdmin)
