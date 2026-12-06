"""
Management command: process pending, stalled, or failed Meta WebhookEvents (Facebook, Instagram, WhatsApp).

Usage:
    python manage.py process_meta_webhook_queue [--limit 50] [--retry-failed] [--retry-stalled]

Ensures robust queue processing, worker-restart recovery, and dead-letter retry mechanism.
"""
from __future__ import annotations

from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.unified_inbox.models import WebhookEvent
from apps.integrations.services.meta_webhook_service import MetaWebhookService


class Command(BaseCommand):
    help = 'Process pending, stalled, or failed Meta WebhookEvents from the queue.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit', type=int, default=50,
            help='Maximum number of events to process in one execution (default: 50).',
        )
        parser.add_argument(
            '--retry-failed', action='store_true',
            help='Reprocess FAILED (dead-letter) events (up to 5 retries).',
        )
        parser.add_argument(
            '--retry-stalled', action='store_true',
            help='Recover stalled PROCESSING events after worker crashes or restarts (older than 10 mins).',
        )

    def handle(self, *args, **options):
        limit = options['limit']
        retry_failed = options['retry_failed']
        retry_stalled = options['retry_stalled']

        statuses = [WebhookEvent.Status.RECEIVED]
        if retry_failed:
            statuses.append(WebhookEvent.Status.FAILED)

        # Worker restart recovery: reset stalled PROCESSING events to RECEIVED
        if retry_stalled:
            stalled_cutoff = timezone.now() - timedelta(minutes=10)
            recovered_count = WebhookEvent.objects.filter(
                provider__in=['meta', 'whatsapp', 'facebook', 'instagram'],
                processing_status=WebhookEvent.Status.PROCESSING,
                received_at__lte=stalled_cutoff,
            ).update(processing_status=WebhookEvent.Status.RECEIVED)
            if recovered_count:
                self.stdout.write(
                    self.style.NOTICE(f'Recovered {recovered_count} stalled PROCESSING events back to RECEIVED.')
                )

        events = WebhookEvent.objects.filter(
            provider__in=['meta', 'whatsapp', 'facebook', 'instagram'],
            processing_status__in=statuses,
            retry_count__lt=5,
        ).order_by('received_at')[:limit]

        total = events.count()
        if not total:
            self.stdout.write(self.style.SUCCESS('No pending Meta webhook events found in queue.'))
            return

        self.stdout.write(f'Processing {total} Meta webhook event(s)...')
        processed = 0
        failed = 0

        for event in events:
            try:
                MetaWebhookService.process_webhook_event(event)
                processed += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(
                    self.style.WARNING(f'  Event #{event.pk} failed: {type(exc).__name__}: {exc}')
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'Finished processing Meta webhook queue — {processed} succeeded, {failed} failed.'
            )
        )
