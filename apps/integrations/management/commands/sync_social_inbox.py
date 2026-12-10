from django.core.management.base import BaseCommand

from apps.integrations.tasks import sync_all_connected_facebook_inboxes


class Command(BaseCommand):
    help = "Flush pending Meta webhooks and sync recent Facebook Messenger conversations with AI auto-replies."

    def handle(self, *args, **options):
        res = sync_all_connected_facebook_inboxes()
        self.stdout.write(
            self.style.SUCCESS(
                f"Social inbox sync complete: webhooks={res['webhooks_processed']}, "
                f"messages={res['messages_synced']}, ai_triggered={res['ai_triggered']}"
            )
        )
