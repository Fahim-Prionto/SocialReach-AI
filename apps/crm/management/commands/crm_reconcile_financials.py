"""Management command: python manage.py crm_reconcile_financials [options]"""
from django.core.management.base import BaseCommand
from apps.crm.services import reconcile_business_financials
from apps.businesses.models import Business


class Command(BaseCommand):
    help = 'Reconcile CRM financial records to detect and optionally repair inconsistencies.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', default=True,
                            help='Report only, do not repair (default).')
        parser.add_argument('--repair', action='store_true', default=False,
                            help='Repair inconsistencies found (overrides --dry-run).')
        parser.add_argument('--business-id', type=int,
                            help='Limit reconciliation to a specific business.')

    def handle(self, *args, **options):
        repair = options['repair']
        business_id = options.get('business_id')

        if repair:
            self.stdout.write(self.style.WARNING(
                'REPAIR MODE: will update inconsistent financial records.'
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                'DRY-RUN: report only, no changes will be made.'
            ))

        qs = Business.objects.filter(status='APPROVED')
        if business_id:
            qs = qs.filter(pk=business_id)

        total_issues = 0
        for biz in qs:
            result = reconcile_business_financials(biz, repair=repair)
            count = result['total']
            total_issues += count
            if count:
                self.stdout.write(
                    self.style.WARNING(f'  Business [{biz.id}] {biz.name}: {count} issue(s)')
                )
                for d in result['discrepancies']:
                    self.stdout.write(f'    - {d["type"]} | {d.get("number", d.get("id", "?"))}')
            else:
                self.stdout.write(f'  Business [{biz.id}] {biz.name}: OK')

        if total_issues == 0:
            self.stdout.write(self.style.SUCCESS('\nAll financials reconciled — 0 issues found.'))
        else:
            self.stdout.write(self.style.ERROR(f'\nTotal issues found: {total_issues}'))
