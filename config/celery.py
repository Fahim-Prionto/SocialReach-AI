import os
from celery import Celery
from celery.signals import before_task_publish, task_postrun, task_prerun

# Set default Django settings module for 'celery' program.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('socialreach_ai')

# Using a string here means the worker doesn't have to serialize
# the configuration object to child processes.
# - namespace='CELERY' means all celery-related configuration keys
#   should have a `CELERY_` prefix.
app.config_from_object('django.conf:settings', namespace='CELERY')

# Load task modules from all registered Django apps.
app.autodiscover_tasks()


@before_task_publish.connect
def _propagate_tenant_schema_header(headers=None, **kwargs):
    """Attach the active business PostgreSQL schema to dispatched Celery task headers."""
    if headers is None:
        return
    try:
        from apps.businesses.schema_manager import get_active_schema

        active = get_active_schema()
        if active and active != 'public' and 'tenant_schema' not in headers:
            headers['tenant_schema'] = active
    except Exception:
        pass


@task_prerun.connect
def _enter_tenant_schema(task=None, **kwargs):
    """Switch PostgreSQL search_path to the originating business schema before task runs."""
    if task is None:
        return
    try:
        from apps.businesses.schema_manager import (
            _active_schema,
            set_connection_search_path,
            validate_schema_name,
        )

        req = getattr(task, 'request', None)
        schema_name = getattr(req, 'tenant_schema', None)
        if not schema_name and req is not None:
            hdrs = getattr(req, 'headers', None) or {}
            schema_name = hdrs.get('tenant_schema')

        target = 'public'
        if schema_name and schema_name != 'public':
            target = validate_schema_name(schema_name)

        if req is not None:
            req._tenant_schema_token = _active_schema.set(target)
        else:
            _active_schema.set(target)
        set_connection_search_path(target)
    except Exception:
        pass


@task_postrun.connect
def _exit_tenant_schema(task=None, **kwargs):
    """Reset PostgreSQL search_path back to public after task completion."""
    try:
        from apps.businesses.schema_manager import _active_schema, set_connection_search_path

        req = getattr(task, 'request', None) if task is not None else None
        token = getattr(req, '_tenant_schema_token', None) if req is not None else None
        if token is not None:
            _active_schema.reset(token)
            delattr(req, '_tenant_schema_token')
        else:
            _active_schema.set('public')
        set_connection_search_path('public')
    except Exception:
        pass


@app.task(bind=True, ignore_result=True)
def debug_task(self):
    print(f'Request: {self.request!r}')
