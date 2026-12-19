from django.core.management.base import BaseCommand

from accounts.models import SupportTeam
from incidents.models import (
    EscalationRule,
    EscalationTrigger,
    Priority,
    Service,
    SLAPolicy,
)

DEFAULT_TEAMS = (
    ("Help Desk", "First-line user support", "helpdesk@servicedesk.local"),
    ("Network Team", "Network, VPN, and connectivity support", "network@servicedesk.local"),
    ("Infrastructure Team", "Servers, cloud, storage, and infrastructure support", "infra@servicedesk.local"),
    ("Security Team", "Security incidents and access reviews", "security@servicedesk.local"),
)

DEFAULT_SERVICES = (
    ("Email & Collaboration", "email-collaboration", "Outlook, calendar, chat, and conferencing", "Help Desk"),
    ("Endpoint & Hardware", "endpoint-hardware", "Laptops, desktops, printers, and peripherals", "Help Desk"),
    ("Network & VPN", "network-vpn", "Corporate Wi-Fi, VPN, DNS, and firewalls", "Network Team"),
    ("Cloud & Infrastructure", "cloud-infrastructure", "Servers, databases, storage, and cloud VMs", "Infrastructure Team"),
    ("Identity & Access", "identity-access", "SSO, MFA, RBAC, and account provisioning", "Security Team"),
    ("Security Operations", "security-operations", "Phishing, malware, vulnerabilities, and audits", "Security Team"),
    ("Business Applications", "business-applications", "ERP, CRM, and internal web applications", "Infrastructure Team"),
)

DEFAULT_SLA_POLICIES = (
    (Priority.CRITICAL, 15, 240, 75),
    (Priority.HIGH, 60, 480, 75),
    (Priority.MEDIUM, 240, 1440, 75),
    (Priority.LOW, 480, 4320, 75),
)

DEFAULT_ESCALATION_RULES = (
    {
        "name": "Critical Response Breach",
        "priority": Priority.CRITICAL,
        "trigger_type": EscalationTrigger.RESPONSE_BREACH,
        "threshold_minutes": 0,
        "escalate_to_team_lead": True,
        "escalate_to_admins": True,
        "notify_assignee": True,
        "bump_priority": False,
    },
    {
        "name": "High SLA At-Risk Warning",
        "priority": Priority.HIGH,
        "trigger_type": EscalationTrigger.AT_RISK,
        "threshold_minutes": 0,
        "escalate_to_team_lead": True,
        "escalate_to_admins": False,
        "notify_assignee": True,
        "bump_priority": False,
    },
    {
        "name": "Resolution Breach Escalation",
        "priority": "",
        "trigger_type": EscalationTrigger.RESOLUTION_BREACH,
        "threshold_minutes": 0,
        "escalate_to_team_lead": True,
        "escalate_to_admins": True,
        "notify_assignee": True,
        "bump_priority": False,
    },
    {
        "name": "Unassigned High Priority Escalation",
        "priority": Priority.HIGH,
        "trigger_type": EscalationTrigger.UNASSIGNED_MINUTES,
        "threshold_minutes": 30,
        "escalate_to_team_lead": True,
        "escalate_to_admins": False,
        "notify_assignee": False,
        "bump_priority": True,
    },
)


class Command(BaseCommand):
    help = "Idempotently seed default support teams, services, SLA policies, and escalation rules."

    def handle(self, *args, **options):
        team_map = {}
        teams_created = 0
        for name, description, email in DEFAULT_TEAMS:
            team, created = SupportTeam.objects.get_or_create(
                name=name,
                defaults={"description": description, "email": email, "is_active": True},
            )
            if not team.email and email:
                team.email = email
                team.save(update_fields=["email"])
            team_map[name] = team
            if created:
                teams_created += 1

        services_created = 0
        for name, slug, description, team_name in DEFAULT_SERVICES:
            _, created = Service.objects.get_or_create(
                slug=slug,
                defaults={
                    "name": name,
                    "description": description,
                    "default_support_team": team_map.get(team_name),
                    "is_active": True,
                },
            )
            if created:
                services_created += 1

        policies_created = 0
        for priority, response_mins, resolution_mins, warning_pct in DEFAULT_SLA_POLICIES:
            _, created = SLAPolicy.objects.get_or_create(
                priority=priority,
                defaults={
                    "response_time_minutes": response_mins,
                    "resolution_time_minutes": resolution_mins,
                    "warning_threshold_percent": warning_pct,
                    "is_active": True,
                },
            )
            if created:
                policies_created += 1

        rules_created = 0
        for rule_data in DEFAULT_ESCALATION_RULES:
            _, created = EscalationRule.objects.get_or_create(
                name=rule_data["name"],
                defaults={**rule_data, "is_active": True},
            )
            if created:
                rules_created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {teams_created} team(s), {services_created} service(s), "
                f"{policies_created} SLA polic(ies), {rules_created} escalation rule(s)."
            )
        )
