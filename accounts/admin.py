from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.utils import timezone

from config.admin import AdminPermissionMixin, service_desk_admin_site
from .models import SupportTeam, User


class CustomUserAdmin(AdminPermissionMixin, UserAdmin):
    list_display = (
        "username",
        "email",
        "role",
        "support_team",
        "is_active",
        "email_verified",
        "last_login",
    )
    list_filter = ("role", "support_team", "is_active", "email_verified")
    search_fields = ("username", "email", "first_name", "last_name", "job_title")
    ordering = ("username",)
    actions = ("activate_users", "deactivate_users")

    fieldsets = UserAdmin.fieldsets + (
        (
            "Service Desk",
            {
                "fields": (
                    "role",
                    "support_team",
                    "job_title",
                    "max_active_tickets",
                    "email_verified",
                    "pending_email",
                    "activated_at",
                    "deactivated_at",
                )
            },
        ),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        (
            "Service Desk",
            {"fields": ("email", "role", "support_team", "job_title", "max_active_tickets")},
        ),
    )
    readonly_fields = ("pending_email", "activated_at", "deactivated_at")

    @admin.action(description="Activate selected users")
    def activate_users(self, request, queryset):
        updated = 0
        for user in queryset:
            user.is_active = True
            user.email_verified = True
            if user.activated_at is None:
                user.activated_at = timezone.now()
            user.deactivated_at = None
            user.save()
            updated += 1
        self.message_user(request, f"Activated {updated} user(s).", messages.SUCCESS)

    @admin.action(description="Deactivate selected users")
    def deactivate_users(self, request, queryset):
        protected = queryset.filter(pk=request.user.pk).exists()
        targets = queryset.exclude(pk=request.user.pk)
        updated = 0
        now = timezone.now()
        for user in targets:
            user.is_active = False
            user.deactivated_at = now
            user.save()
            updated += 1
        if protected:
            self.message_user(
                request,
                "Skipped your own admin account to prevent lockout.",
                messages.WARNING,
            )
        self.message_user(request, f"Deactivated {updated} user(s).", messages.SUCCESS)


class SupportTeamAdmin(AdminPermissionMixin, admin.ModelAdmin):
    list_display = ("name", "email", "is_active", "member_count")
    list_filter = ("is_active",)
    search_fields = ("name", "description", "email")

    def member_count(self, obj):
        return obj.members.filter(is_active=True).count()

    member_count.short_description = "Active Members"


service_desk_admin_site.register(User, CustomUserAdmin)
service_desk_admin_site.register(SupportTeam, SupportTeamAdmin)
