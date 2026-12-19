from datetime import timedelta

from django.db import migrations


def seed_service_desk_data(apps, schema_editor):
    SupportTeam = apps.get_model("accounts", "SupportTeam")
    Service = apps.get_model("incidents", "Service")
    SLAPolicy = apps.get_model("incidents", "SLAPolicy")
    EscalationRule = apps.get_model("incidents", "EscalationRule")
    Incident = apps.get_model("incidents", "Incident")

    team_emails = {
        "Help Desk": "helpdesk@servicedesk.local",
        "Network Team": "network@servicedesk.local",
        "Infrastructure Team": "infra@servicedesk.local",
        "Security Team": "security@servicedesk.local",
    }
    team_map = {}
    for name, email in team_emails.items():
        team, _ = SupportTeam.objects.get_or_create(
            name=name,
            defaults={"description": f"{name} support", "email": email, "is_active": True},
        )
        if not team.email:
            team.email = email
            team.save(update_fields=["email"])
        team_map[name] = team

    services = (
        ("Email & Collaboration", "email-collaboration", "Outlook, calendar, chat, and conferencing", "Help Desk"),
        ("Endpoint & Hardware", "endpoint-hardware", "Laptops, desktops, printers, and peripherals", "Help Desk"),
        ("Network & VPN", "network-vpn", "Corporate Wi-Fi, VPN, DNS, and firewalls", "Network Team"),
        ("Cloud & Infrastructure", "cloud-infrastructure", "Servers, databases, storage, and cloud VMs", "Infrastructure Team"),
        ("Identity & Access", "identity-access", "SSO, MFA, RBAC, and account provisioning", "Security Team"),
        ("Security Operations", "security-operations", "Phishing, malware, vulnerabilities, and audits", "Security Team"),
        ("Business Applications", "business-applications", "ERP, CRM, and internal web applications", "Infrastructure Team"),
    )
    for name, slug, description, team_name in services:
        Service.objects.get_or_create(
            slug=slug,
            defaults={
                "name": name,
                "description": description,
                "default_support_team": team_map.get(team_name),
                "is_active": True,
            },
        )

    policies = {
        "CRITICAL": (15, 240, 75),
        "HIGH": (60, 480, 75),
        "MEDIUM": (240, 1440, 75),
        "LOW": (480, 4320, 75),
    }
    for priority, (resp_mins, res_mins, warn_pct) in policies.items():
        SLAPolicy.objects.get_or_create(
            priority=priority,
            defaults={
                "response_time_minutes": resp_mins,
                "resolution_time_minutes": res_mins,
                "warning_threshold_percent": warn_pct,
                "is_active": True,
            },
        )

    rules = (
        {
            "name": "Critical Response Breach",
            "priority": "CRITICAL",
            "trigger_type": "RESPONSE_BREACH",
            "threshold_minutes": 0,
            "escalate_to_team_lead": True,
            "escalate_to_admins": True,
            "notify_assignee": True,
            "bump_priority": False,
        },
        {
            "name": "High SLA At-Risk Warning",
            "priority": "HIGH",
            "trigger_type": "AT_RISK",
            "threshold_minutes": 0,
            "escalate_to_team_lead": True,
            "escalate_to_admins": False,
            "notify_assignee": True,
            "bump_priority": False,
        },
        {
            "name": "Resolution Breach Escalation",
            "priority": "",
            "trigger_type": "RESOLUTION_BREACH",
            "threshold_minutes": 0,
            "escalate_to_team_lead": True,
            "escalate_to_admins": True,
            "notify_assignee": True,
            "bump_priority": False,
        },
        {
            "name": "Unassigned High Priority Escalation",
            "priority": "HIGH",
            "trigger_type": "UNASSIGNED_MINUTES",
            "threshold_minutes": 30,
            "escalate_to_team_lead": True,
            "escalate_to_admins": False,
            "notify_assignee": False,
            "bump_priority": True,
        },
    )
    for rule_data in rules:
        EscalationRule.objects.get_or_create(
            name=rule_data["name"],
            defaults={**rule_data, "is_active": True},
        )

    # Backfill SLA deadlines for any pre-existing incidents
    for incident in Incident.objects.filter(response_due_at__isnull=True) | Incident.objects.filter(
        resolution_due_at__isnull=True
    ):
        resp_mins, res_mins, _ = policies.get(incident.priority, policies["MEDIUM"])
        update_fields = []
        if incident.response_due_at is None:
            incident.response_due_at = incident.created_at + timedelta(minutes=resp_mins)
            update_fields.append("response_due_at")
        if incident.resolution_due_at is None:
            incident.resolution_due_at = incident.created_at + timedelta(minutes=res_mins)
            update_fields.append("resolution_due_at")
        if update_fields:
            incident.save(update_fields=update_fields)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_alter_supportteam_options_supportteam_email_and_more"),
        ("incidents", "0003_escalationevent_escalationrule_incidentattachment_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_service_desk_data, noop_reverse),
    ]
