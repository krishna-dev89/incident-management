from django.contrib.admin import AdminSite


class AdminPermissionMixin:
    @staticmethod
    def _can_administer(request):
        user = request.user
        return bool(user and user.is_active and getattr(user, "role", None) == "ADMIN")

    def has_module_permission(self, request):
        return self._can_administer(request)

    def has_view_permission(self, request, obj=None):
        return self._can_administer(request)

    def has_change_permission(self, request, obj=None):
        return self._can_administer(request)

    def has_add_permission(self, request):
        return self._can_administer(request)

    def has_delete_permission(self, request, obj=None):
        return self._can_administer(request)


class ServiceDeskAdminSite(AdminSite):
    site_header = "IT Service Desk Administration"
    site_title = "IT Service Desk Admin"
    index_title = "Administration"
    index_template = None

    def has_permission(self, request):
        user = request.user
        return bool(
            user
            and user.is_active
            and getattr(user, "role", None) == "ADMIN"
        )


service_desk_admin_site = ServiceDeskAdminSite(name="service_desk_admin")
