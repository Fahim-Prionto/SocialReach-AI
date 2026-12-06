from django.apps import AppConfig


class ContentStudioConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.content_studio'
    verbose_name = 'Content Studio & Social Scheduler'

    def ready(self):
        import apps.content_studio.signals  # noqa: F401
