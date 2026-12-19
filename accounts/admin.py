from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from config.admin import AdminPermissionMixin, service_desk_admin_site
from .models import SupportTeam, User


class CustomUserAdmin(AdminPermissionMixin, UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Service desk", {"fields": ("role", "support_team")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Service desk", {"fields": ("role", "support_team")}),)


class SupportTeamAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)


service_desk_admin_site.register(User, CustomUserAdmin)
service_desk_admin_site.register(SupportTeam, SupportTeamAdmin)
