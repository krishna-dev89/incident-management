from django.db import migrations


def seed_support_teams(apps, schema_editor):
    SupportTeam = apps.get_model("accounts", "SupportTeam")
    teams = (
        ("Help Desk", "First-line user support"),
        ("Network Team", "Network, VPN, and connectivity support"),
        ("Infrastructure Team", "Servers, storage, and infrastructure support"),
        ("Security Team", "Security incidents and access reviews"),
    )

    for name, description in teams:
        SupportTeam.objects.get_or_create(
            name=name,
            defaults={"description": description, "is_active": True},
        )


def remove_seed_support_teams(apps, schema_editor):
    SupportTeam = apps.get_model("accounts", "SupportTeam")
    SupportTeam.objects.filter(
        name__in=("Help Desk", "Network Team", "Infrastructure Team", "Security Team")
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_support_teams, remove_seed_support_teams),
    ]
