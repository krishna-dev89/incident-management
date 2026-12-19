from django.contrib import admin

from config.admin import AdminPermissionMixin, service_desk_admin_site
from .models import AuditLog, Incident, IncidentComment


class IncidentAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("ticket_key", "title", "status", "priority", "support_team", "assignee")
    list_filter = ("status", "priority", "support_team")
    search_fields = ("ticket_key", "title", "description")


class IncidentCommentAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("incident", "author", "is_internal", "created_at")
    list_filter = ("is_internal",)


class AuditLogAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("incident", "field_name", "old_value", "new_value", "actor", "created_at")
    list_filter = ("field_name",)


service_desk_admin_site.register(Incident, IncidentAdmin)
service_desk_admin_site.register(IncidentComment, IncidentCommentAdmin)
service_desk_admin_site.register(AuditLog, AuditLogAdmin)
