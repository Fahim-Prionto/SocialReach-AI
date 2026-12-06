"""Django management command to audit and repair campaign counters, stale leases, and stalled states."""
from django.core.management.base import BaseCommand
from apps.businesses.models import Business
from apps.campaigns.services.reconciliation_service import CampaignReconciliationService


class Command(BaseCommand):
    help = "Audit and optionally repair campaign counters, expired processing leases, and stalled completion states."

    def add_arguments(self, parser):
        parser.add_argument('--business-id', type=int, default=None, help='Scope to a specific Business ID')
        parser.add_argument('--campaign-id', type=int, default=None, help='Scope to a specific Campaign ID')
        parser.add_argument('--repair', action='store_true', help='Apply safe repairs instead of dry-run')

    def handle(self, *args, **options):
        business = None
        if options['business_id']:
            business = Business.objects.get(pk=options['business_id'])

        dry_run = not options['repair']
        report = CampaignReconciliationService.reconcile_business(
            business=business,
            campaign_id=options['campaign_id'],
            dry_run=dry_run,
        )
        mode = 'DRY-RUN' if dry_run else 'REPAIR'
        self.stdout.write(
            f"[{mode}] Checked {report['campaigns_checked']} campaign(s): "
            f"{report['total_discrepancies']} discrepancies found, {report['repairs_applied']} repaired."
        )
        for item in report['discrepancies']:
            self.stdout.write(f"  - [{item['type']}] Campaign #{item['campaign_id']}: {item['detail']}")
