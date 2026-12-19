from django.urls import path

from . import views

urlpatterns = [
    path("", views.incident_list, name="incident_list"),
    path("dashboard/", views.incident_list, name="dashboard"),
    path("performance/", views.performance_dashboard, name="performance_dashboard"),
    path("teams/", views.team_workload, name="team_workload"),
    path("incidents/new/", views.incident_create, name="incident_create"),
    path("incidents/<int:pk>/", views.incident_detail, name="incident_detail"),
    path("incidents/<int:pk>/edit/", views.incident_edit, name="incident_edit"),
    path("incidents/<int:pk>/acknowledge/", views.incident_acknowledge, name="incident_acknowledge"),
    path("incidents/<int:pk>/status/", views.incident_status_update, name="incident_status_update"),
    path("incidents/<int:pk>/resolve/", views.incident_resolve, name="incident_resolve"),
    path("incidents/<int:pk>/close/", views.incident_close, name="incident_close"),
    path("incidents/<int:pk>/reopen/", views.incident_reopen, name="incident_reopen"),
    path("incidents/<int:pk>/assign/", views.incident_assign, name="incident_assign"),
    path("incidents/<int:pk>/escalate/", views.incident_escalate, name="incident_escalate"),
    path("incidents/<int:pk>/comment/", views.incident_comment, name="incident_comment"),
    path("incidents/<int:pk>/attachments/upload/", views.incident_attachment_upload, name="incident_attachment_upload"),
    path(
        "incidents/<int:pk>/attachments/<int:attachment_id>/download/",
        views.incident_attachment_download,
        name="incident_attachment_download",
    ),
    path(
        "incidents/<int:pk>/attachments/<int:attachment_id>/delete/",
        views.incident_attachment_delete,
        name="incident_attachment_delete",
    ),
]
