"""
Management command: prune_automation_logs
Prunes old workflow execution logs and trigger events per business retention policy.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Prune old workflow execution logs per business retention policy."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            default=False,
            help='Show what would be deleted without deleting.',
        )
        parser.add_argument(
            '--days',
            type=int,
            default=None,
            help='Override retention days for all businesses.',
        )

    def handle(self, *args, **options):
        from apps.automation.models import AutomationSettings, WorkflowExecution, WorkflowTriggerEvent

        dry_run = options['dry_run']
        override_days = options['days']
        total_deleted = 0

        for settings_obj in AutomationSettings.objects.select_related('business').all():
            retention_days = override_days or settings_obj.log_retention_days or 30
            cutoff = timezone.now() - timezone.timedelta(days=retention_days)

            qs = WorkflowExecution.objects.filter(
                business=settings_obj.business,
                status__in=['COMPLETED', 'CANCELLED', 'FAILED'],
                completed_at__lt=cutoff,
            )
            count = qs.count()

            if dry_run:
                self.stdout.write(
                    f"[DRY RUN] Business #{settings_obj.business_id}: "
                    f"would delete {count} execution logs (older than {retention_days} days)."
                )
            else:
                qs.delete()
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Business #{settings_obj.business_id}: deleted {count} execution logs."
                    )
                )
            total_deleted += count

            # Prune old trigger events too
            event_qs = WorkflowTriggerEvent.objects.filter(
                business=settings_obj.business,
                processed=True,
                received_at__lt=cutoff,
            )
            event_count = event_qs.count()
            if not dry_run:
                event_qs.delete()
            self.stdout.write(
                f"  Trigger events: {'would delete' if dry_run else 'deleted'} {event_count}."
            )

        self.stdout.write(self.style.SUCCESS(f"\nTotal: {total_deleted} execution records processed."))
