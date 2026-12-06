from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    name = 'apps.integrations'

    def ready(self):
        # Register system check for production queue configuration
        from django.core.checks import register
        from apps.integrations.checks import check_webhook_queue_config
        register(check_webhook_queue_config)
