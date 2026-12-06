"""
Django system checks for the integrations app.

Validates critical production configuration for the webhook processing queue
(Celery broker and Redis availability) when WEBHOOK_QUEUE_BACKEND is set to 'celery'.

These checks run with:
  python manage.py check
  python manage.py runserver
  gunicorn startup

They produce warnings in development (DEBUG=True) and errors in production (DEBUG=False).
"""
from __future__ import annotations

import sys
from urllib.parse import urlparse

from django.conf import settings
from django.core.checks import Error, Warning, register


def _is_test_run() -> bool:
    """Check if Django test runner or test suite is active."""
    return 'test' in sys.argv or 'pytest' in sys.modules


def check_webhook_queue_config(app_configs, **kwargs):
    """
    Check that the webhook queue backend is properly configured.

    - In production (DEBUG=False, WEBHOOK_QUEUE_BACKEND='celery'): Error if
      CELERY_BROKER_URL is not set or Redis is unreachable.
    - In development (DEBUG=True, WEBHOOK_QUEUE_BACKEND='celery'): Warning if
      CELERY_BROKER_URL is not set.
    - If WEBHOOK_QUEUE_BACKEND='sync': no check needed.
    """
    errors = []
    backend = getattr(settings, 'WEBHOOK_QUEUE_BACKEND', 'celery')
    debug = getattr(settings, 'DEBUG', False)

    if backend != 'celery':
        # sync mode — explicitly configured for dev; no check needed
        if not debug:
            errors.append(
                Warning(
                    "WEBHOOK_QUEUE_BACKEND is set to 'sync'. "
                    "This disables background processing and is not suitable for production use. "
                    "Set WEBHOOK_QUEUE_BACKEND=celery and start a Celery worker before deploying.",
                    hint="Set WEBHOOK_QUEUE_BACKEND=celery in production environment.",
                    id='integrations.W001',
                )
            )
        return errors

    # Celery backend — check broker URL is configured
    broker_url = getattr(settings, 'CELERY_BROKER_URL', '')
    if not broker_url:
        issue = Error if not debug else Warning
        errors.append(
            issue(
                "WEBHOOK_QUEUE_BACKEND is 'celery' but CELERY_BROKER_URL is not configured. "
                "Webhook events cannot be dispatched to background workers.",
                hint="Set CELERY_BROKER_URL=redis://127.0.0.1:6379/0 in your .env file.",
                id='integrations.E001' if not debug else 'integrations.W002',
            )
        )
        return errors

    # Optionally probe Redis reachability (non-blocking, fail fast)
    # Only probe in production to avoid slowing dev startup
    # Skip during test runs (Django sets TEST in the database config)
    if not debug and not _is_test_run():
        try:
            import redis as redis_lib
            parsed = _parse_redis_url(broker_url)
            if parsed:
                r = redis_lib.Redis(
                    host=parsed['host'],
                    port=parsed['port'],
                    db=parsed['db'],
                    socket_connect_timeout=2,
                    socket_timeout=2,
                )
                r.ping()
        except ImportError:
            pass  # redis package not installed; Celery will handle this
        except Exception as exc:
            sanitized = broker_url.split('@')[-1] if '@' in broker_url else broker_url
            errors.append(
                Error(
                    f"Cannot connect to Celery broker at {sanitized!r}: {type(exc).__name__}. "
                    "Webhook events will not be processed until Redis is reachable.",
                    hint="Start the Redis server and verify CELERY_BROKER_URL is correct.",
                    id='integrations.E002',
                )
            )

    return errors


def _parse_redis_url(url: str) -> dict | None:
    """Parse a redis:// URL into host/port/db components."""
    try:
        # redis://[:password@]host[:port]/db
        if not url.startswith('redis://') and not url.startswith('rediss://'):
            return None
        parsed = urlparse(url)
        return {
            'host': parsed.hostname or '127.0.0.1',
            'port': parsed.port or 6379,
            'db': int(parsed.path.lstrip('/') or '0'),
        }
    except Exception:
        return None
