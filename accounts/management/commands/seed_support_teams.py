from django.core.management.base import BaseCommand

from accounts.models import SupportTeam


class Command(BaseCommand):
    help = "Create default support teams if they do not already exist"

    def handle(self, *args, **options):
        teams = [
            ("Help Desk", "First-line user support"),
            ("Network Team", "Network, VPN, and connectivity support"),
            ("Infrastructure Team", "Servers, storage, and infrastructure support"),
            ("Security Team", "Security incidents and access reviews"),
        ]

        created_count = 0
        for name, description in teams:
            _, created = SupportTeam.objects.get_or_create(
                name=name,
                defaults={"description": description, "is_active": True},
            )
            if created:
                created_count += 1

        self.stdout.write(self.style.SUCCESS(f"Created {created_count} support team(s)."))
