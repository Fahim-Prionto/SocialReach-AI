"""
Management command: process pending WebhookEvents.

Usage:
    python manage.py process_webhook_queue [--limit 50] [--provider whatsapp]

This command is used as a fallback / retry mechanism for failed webhook processing.
It can be run via cron (e.g. every 5 minutes) in production.

Example crontab entry:
    */5 * * * * /path/to/.venv/bin/python /path/to/manage.py process_webhook_queue --limit 100
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.unified_inbox.models import WebhookEvent
from apps.whatsapp.services.webhook_service import WhatsAppWebhookService


class Command(BaseCommand):
    help = 'Process pending or failed WebhookEvents from the queue.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit', type=int, default=50,
            help='Maximum number of events to process in one run (default: 50).',
        )
        parser.add_argument(
            '--provider', type=str, default='whatsapp',
            help='Filter by provider name (default: whatsapp).',
        )
        parser.add_argument(
            '--retry-failed', action='store_true',
            help='Also reprocess FAILED events (up to 3 retries).',
        )

    def handle(self, *args, **options):
        limit = options['limit']
        provider = options['provider']
        retry_failed = options['retry_failed']

        statuses = [WebhookEvent.Status.RECEIVED]
        if retry_failed:
            statuses.append(WebhookEvent.Status.FAILED)

        events = WebhookEvent.objects.filter(
            provider=provider,
            processing_status__in=statuses,
            retry_count__lt=3,
        ).order_by('received_at')[:limit]

        total = events.count()
        if not total:
            self.stdout.write(self.style.SUCCESS('No pending webhook events.'))
            return

        self.stdout.write(f'Processing {total} webhook event(s)…')
        processed = failed = 0

        for event in events:
            try:
                WhatsAppWebhookService.process_webhook_event(event)
                processed += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(
                    self.style.WARNING(f'  Event #{event.pk} failed: {type(exc).__name__}')
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'Done — {processed} processed, {failed} failed out of {total}.'
            )
        )
