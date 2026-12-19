from django.core.management.base import BaseCommand

from incidents.sla import evaluate_escalations


class Command(BaseCommand):
    help = "Evaluate active incidents for SLA breaches and trigger configured escalation rules."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report breaches and escalations without saving changes or sending emails.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        summary = evaluate_escalations(dry_run=dry_run)
        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}Checked {summary['checked']} active incident(s): "
                f"{summary['breaches_marked']} breach flag(s) updated, "
                f"{summary['escalations_triggered']} escalation(s) triggered."
            )
        )
