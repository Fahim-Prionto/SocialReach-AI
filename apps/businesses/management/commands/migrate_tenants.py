from django.core.management.base import BaseCommand

from apps.businesses.models import Business
from apps.businesses.schema_manager import provision_business_schema, tenant_schema_context


class Command(BaseCommand):
    help = 'Provision and migrate PostgreSQL schemas for all approved businesses.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--business-id',
            type=int,
            help='Migrate only a specific Business ID.',
        )

    def handle(self, *args, **options):
        with tenant_schema_context('public'):
            qs = Business.objects.filter(status=Business.Status.APPROVED).order_by('id')
            if options.get('business_id'):
                qs = qs.filter(pk=options['business_id'])
            businesses = list(qs)

        if not businesses:
            self.stdout.write(self.style.WARNING('No approved businesses found to migrate.'))
            return

        for biz in businesses:
            schema_name = provision_business_schema(biz)
            self.stdout.write(self.style.SUCCESS(f'Migrated schema {schema_name} for {biz.name} (#{biz.pk})'))
