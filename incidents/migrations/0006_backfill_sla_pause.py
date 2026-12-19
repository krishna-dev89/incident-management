from django.db import migrations


def pause_pending_incidents(apps, schema_editor):
    """Stop the clock for tickets already waiting on the user, from when they entered that status."""
    Incident = apps.get_model("incidents", "Incident")
    AuditLog = apps.get_model("incidents", "AuditLog")
    for incident in Incident.objects.filter(status="PENDING_USER", sla_paused_at__isnull=True):
        entered = (
            AuditLog.objects.filter(incident=incident, field_name="status", new_value="PENDING_USER")
            .order_by("-created_at")
            .values_list("created_at", flat=True)
            .first()
        )
        Incident.objects.filter(pk=incident.pk).update(sla_paused_at=entered or incident.updated_at)


class Migration(migrations.Migration):
    dependencies = [("incidents", "0005_sla_clock_pause")]

    operations = [migrations.RunPython(pause_pending_incidents, migrations.RunPython.noop)]
