"""
PostgreSQL schema-per-business isolation engine for SocialReach AI.

- Shared platform tables (users, businesses, subscriptions, superadmin, integrations,
  webhook events, audit logs, Django core) reside in the ``public`` schema.
- Tenant operational tables (contacts, CRM, unified inbox conversations/messages,
  AI assistant, knowledge base, automation, campaigns, content studio, analytics,
  team management, notifications, support, payments) reside in each approved
  business's dedicated PostgreSQL schema (e.g. ``tenant_<business_id>``).
"""
from __future__ import annotations

import logging
import re
import shutil
import zlib
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction
from django.db.backends.signals import connection_created
from django.utils import timezone

logger = logging.getLogger(__name__)

SCHEMA_NAME_RE = re.compile(r'^[a-z][a-z0-9_]{0,62}$')

SHARED_APP_LABELS = frozenset({
    'admin',
    'auth',
    'contenttypes',
    'sessions',
    'messages',
    'staticfiles',
    'rest_framework',
    'corsheaders',
    'django_filters',
    'accounts',
    'businesses',
    'subscriptions',
    'superadmin',
    'audit_logs',
    'website_cms',
    'integrations',
})

SHARED_ONLY_MODELS = frozenset({
    ('unified_inbox', 'webhookevent'),
})

TENANT_APP_LABELS = frozenset({
    'dashboard',
    'unified_inbox',
    'whatsapp',
    'social_media',
    'ai_assistant',
    'knowledge_base',
    'automation',
    'contacts',
    'crm',
    'campaigns',
    'content_studio',
    'scheduler',
    'analytics',
    'team_management',
    'notifications',
    'support',
    'payments',
})

_active_schema: ContextVar[str] = ContextVar('active_tenant_schema', default='public')
_migration_mode: ContextVar[str] = ContextVar('tenant_migration_mode', default='public')


def validate_schema_name(schema_name: str) -> str:
    """Validate that a PostgreSQL schema identifier is strictly safe."""
    if not schema_name or not SCHEMA_NAME_RE.match(schema_name):
        raise ValueError(f"Invalid PostgreSQL schema name: {schema_name!r}")
    if schema_name in {'pg_catalog', 'information_schema'} or schema_name.startswith('pg_'):
        raise ValueError(f"Reserved PostgreSQL schema name is not allowed: {schema_name!r}")
    return schema_name


def get_active_schema() -> str:
    """Return the currently active schema name in this execution context."""
    return _active_schema.get()


def set_connection_search_path(schema_name: str, db_conn=None) -> None:
    """Apply PostgreSQL search_path on the active connection."""
    conn = db_conn or connection
    if getattr(conn, 'vendor', None) != 'postgresql':
        return

    target = schema_name or 'public'
    if target != 'public':
        validate_schema_name(target)
        sql = f'SET search_path TO "{target}", public'
    else:
        sql = 'SET search_path TO public'

    with conn.cursor() as cursor:
        cursor.execute(sql)


def _on_connection_created(sender, connection=None, **kwargs):
    """Ensure newly opened DB connections immediately inherit active tenant search_path."""
    if connection is None or getattr(connection, 'vendor', None) != 'postgresql':
        return
    active = _active_schema.get()
    if active and active != 'public':
        try:
            set_connection_search_path(active, db_conn=connection)
        except Exception:
            logger.exception("Failed to initialize search_path for schema %s", active)


connection_created.connect(_on_connection_created, dispatch_uid='socialreach_tenant_search_path')


def resolve_business_schema_name(business_or_schema) -> str:
    """Resolve a Business instance or schema string into a schema name (or 'public')."""
    if business_or_schema is None:
        return 'public'
    if isinstance(business_or_schema, str):
        return 'public' if business_or_schema == 'public' else validate_schema_name(business_or_schema)
    schema_name = getattr(business_or_schema, 'schema_name', None)
    if schema_name and getattr(business_or_schema, 'schema_provisioned', False):
        return validate_schema_name(schema_name)
    return 'public'


@contextmanager
def tenant_schema_context(business_or_schema) -> Iterator[str]:
    """
    Context manager that routes ORM queries to the given business's PostgreSQL schema
    and restores the previous schema on exit.
    """
    target_schema = resolve_business_schema_name(business_or_schema)
    prev_schema = _active_schema.get()
    token = _active_schema.set(target_schema)
    try:
        set_connection_search_path(target_schema)
        yield target_schema
    finally:
        _active_schema.reset(token)
        try:
            set_connection_search_path(prev_schema)
        except Exception:
            logger.exception("Failed to restore PostgreSQL search_path to %s", prev_schema)


class TenantSchemaRouter:
    """
    Django database router separating ``public`` shared tables from per-business
    PostgreSQL tenant schema tables during migrations.
    """

    def allow_relation(self, obj1, obj2, **hints) -> bool:
        return True

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        mode = _migration_mode.get()
        normalized_model = (model_name or '').lower()

        if mode == 'tenant':
            if app_label in SHARED_APP_LABELS:
                return False
            if (app_label, normalized_model) in SHARED_ONLY_MODELS:
                return False
            if app_label in TENANT_APP_LABELS:
                return True
            return False

        # Public migration mode
        if app_label in SHARED_APP_LABELS:
            return True
        if (app_label, normalized_model) in SHARED_ONLY_MODELS:
            return True
        if app_label in TENANT_APP_LABELS:
            return False
        return None


def _ensure_tenant_migration_table(schema_name: str) -> None:
    """
    Create ``<schema_name>.django_migrations`` and seed shared-app migration
    history from ``public.django_migrations`` so tenant migrations satisfy
    foreign-key dependencies on shared apps (e.g. ``businesses``, ``accounts``).
    """
    validate_schema_name(schema_name)
    if connection.vendor != 'postgresql':
        return

    with connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
        cursor.execute(
            f'''
            CREATE TABLE IF NOT EXISTS "{schema_name}".django_migrations (
                id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                app character varying(255) NOT NULL,
                name character varying(255) NOT NULL,
                applied timestamp with time zone NOT NULL
            )
            '''
        )
        shared_apps = tuple(sorted(SHARED_APP_LABELS))
        cursor.execute(
            f'''
            INSERT INTO "{schema_name}".django_migrations (app, name, applied)
            SELECT p.app, p.name, p.applied
            FROM public.django_migrations p
            WHERE p.app = ANY(%s)
              AND NOT EXISTS (
                  SELECT 1 FROM "{schema_name}".django_migrations t
                  WHERE t.app = p.app AND t.name = p.name
              )
            ''',
            [list(shared_apps)],
        )


def schema_exists(schema_name: str) -> bool:
    """Return True if the given PostgreSQL schema currently exists."""
    if not schema_name or connection.vendor != 'postgresql':
        return False
    validate_schema_name(schema_name)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS(SELECT 1 FROM information_schema.schemata WHERE schema_name = %s)",
            [schema_name],
        )
        row = cursor.fetchone()
    return bool(row and row[0])


def list_schema_tables(schema_name: str) -> list[str]:
    """Return sorted table names residing inside a PostgreSQL schema."""
    if not schema_name or connection.vendor != 'postgresql':
        return []
    validate_schema_name(schema_name)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT tablename
            FROM pg_catalog.pg_tables
            WHERE schemaname = %s
            ORDER BY tablename
            """,
            [schema_name],
        )
        return [row[0] for row in cursor.fetchall()]


def _schema_advisory_lock_id(schema_name: str) -> int:
    """Return a deterministic positive 31-bit integer lock key for a schema name."""
    return zlib.crc32(schema_name.encode('utf-8')) & 0x7FFFFFFF


@contextmanager
def _postgresql_schema_lock(schema_name: str) -> Iterator[None]:
    """Serialize concurrent schema provisioning/migration on the same tenant schema."""
    if connection.vendor != 'postgresql':
        yield
        return

    lock_id = _schema_advisory_lock_id(schema_name)
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_lock(%s)', [lock_id])
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [lock_id])
        except Exception:
            logger.exception("Failed to release advisory lock for schema '%s'", schema_name)


def _run_tenant_migrations(schema_name: str) -> None:
    """Ensure migration table exists and execute all pending tenant migrations."""
    if connection.vendor == 'postgresql':
        with tenant_schema_context('public'):
            _ensure_tenant_migration_table(schema_name)

    prev_schema = _active_schema.get()
    schema_token = _active_schema.set(schema_name)
    mode_token = _migration_mode.set('tenant')
    try:
        set_connection_search_path(schema_name)
        call_command('migrate', verbosity=0, interactive=False)
    finally:
        _migration_mode.reset(mode_token)
        _active_schema.reset(schema_token)
        set_connection_search_path(prev_schema)


def provision_business_schema(business) -> str:
    """
    Create an isolated PostgreSQL schema for ``business`` (if missing) and
    automatically run all tenant app migrations to provision its tables.
    Serialized per-schema via PostgreSQL advisory locks and self-heals if a
    previous interrupted provisioning left partial tables behind.
    """
    if not business or not business.pk:
        raise ValueError("Cannot provision schema for an unsaved Business.")

    was_already_provisioned = bool(getattr(business, 'schema_provisioned', False))
    schema_name = validate_schema_name(business.get_expected_schema_name())
    if business.schema_name != schema_name:
        business.schema_name = schema_name
        business.save(update_fields=['schema_name', 'updated_at'])

    with _postgresql_schema_lock(schema_name):
        business.refresh_from_db(fields=['schema_provisioned', 'schema_provisioned_at', 'schema_name'])
        was_already_provisioned = bool(getattr(business, 'schema_provisioned', False))
        try:
            _run_tenant_migrations(schema_name)
        except Exception as exc:
            err_lower = str(exc).lower()
            is_partial_collision = any(
                hint in err_lower
                for hint in ('pg_type_typname_nsp_index', 'already exists', 'duplicatetable')
            )
            if (
                connection.vendor == 'postgresql'
                and not was_already_provisioned
                and is_partial_collision
                and not connection.in_atomic_block
            ):
                logger.warning(
                    "Detected incomplete/colliding unprovisioned schema '%s' (%s); dropping and re-provisioning cleanly.",
                    schema_name,
                    exc,
                )
                drop_business_schema(schema_name)
                _run_tenant_migrations(schema_name)
            else:
                raise

    now = timezone.now()
    with tenant_schema_context('public'):
        business.schema_name = schema_name
        business.schema_provisioned = True
        business.schema_provisioned_at = business.schema_provisioned_at or now
        business.save(update_fields=['schema_name', 'schema_provisioned', 'schema_provisioned_at', 'updated_at'])

    logger.info("Provisioned isolated schema '%s' for business #%s (%s)", schema_name, business.pk, business.name)
    return schema_name


def drop_business_schema(business_or_schema: str | object) -> bool:
    """
    Drop a business's PostgreSQL schema and CASCADE-delete all tables and data inside it.
    Returns True if a schema name was targeted/dropped.
    """
    if isinstance(business_or_schema, str):
        schema_name = validate_schema_name(business_or_schema)
    else:
        schema_name = getattr(business_or_schema, 'schema_name', None)
        if not schema_name and getattr(business_or_schema, 'pk', None):
            schema_name = f"tenant_{business_or_schema.pk}"
        if not schema_name:
            return False
        schema_name = validate_schema_name(schema_name)

    if connection.vendor == 'postgresql':
        with tenant_schema_context('public'):
            with connection.cursor() as cursor:
                cursor.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')

    logger.info("Dropped PostgreSQL schema '%s' (CASCADE)", schema_name)
    return True


def _cleanup_business_media(business_id: int) -> None:
    """Delete per-business uploaded media directories cleanly."""
    media_root = Path(getattr(settings, 'MEDIA_ROOT', ''))
    if not media_root:
        return
    for rel in (
        Path('crm') / 'documents' / f'business_{business_id}',
        Path('knowledge_base') / f'business_{business_id}',
    ):
        target = media_root / rel
        if target.exists() and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def delete_user_account_safely(user, *, admin_user=None, reason: str = '', ip_address: str | None = None, log_audit: bool = True) -> str:
    """
    Permanently delete a non-superadmin User row from ``public`` without triggering
    Django ORM Collector lookups against tenant-only tables absent from ``public``.
    """
    from django.contrib.admin.models import LogEntry
    from django.core.exceptions import ValidationError
    from apps.audit_logs.models import PlatformAuditLog
    from apps.businesses.models import Business, BusinessMembership
    from apps.integrations.models import OAuthState
    from apps.subscriptions.models import (
        PaymentTransaction,
        SubscriptionAuditLog,
        SubscriptionChange,
    )
    from apps.superadmin.models import (
        PlatformAIProvider,
        PlatformAdminRole,
        PlatformSettings,
        SupportAccessSession,
    )

    if user is None:
        raise ValidationError("User not found.")
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False) or getattr(user, 'role', '') == 'SUPER_ADMIN':
        raise ValidationError("Super Admin / staff accounts cannot be deleted.")
    if admin_user is not None and getattr(admin_user, 'pk', None) == user.pk:
        raise ValidationError("You cannot delete your own account.")

    with tenant_schema_context('public'):
        if Business.objects.filter(owner_id=user.pk).exists():
            raise ValidationError("This user still owns a business. Delete their business first.")
        if BusinessMembership.objects.filter(user_id=user.pk).exists():
            raise ValidationError("This user still belongs to an active business. Delete or remove their business membership first.")

        user_id = user.pk
        user_email = user.email

        with transaction.atomic():
            LogEntry.objects.filter(user_id=user_id).delete()
            PlatformSettings.objects.filter(updated_by_id=user_id).update(updated_by=None)
            PlatformAdminRole.objects.filter(user_id=user_id).delete()
            PlatformAdminRole.objects.filter(assigned_by_id=user_id).update(assigned_by=None)
            SupportAccessSession.objects.filter(admin_user_id=user_id).delete()
            PlatformAIProvider.objects.filter(created_by_id=user_id).update(created_by=None)
            PaymentTransaction.objects.filter(submitted_by_id=user_id).update(submitted_by=None)
            PaymentTransaction.objects.filter(verified_by_id=user_id).update(verified_by=None)
            SubscriptionChange.objects.filter(actor_id=user_id).update(actor=None)
            SubscriptionAuditLog.objects.filter(actor_id=user_id).update(actor=None)
            OAuthState.objects.filter(user_id=user_id).delete()
            PlatformAuditLog.objects.filter(actor_id=user_id).update(actor=None)

            user.groups.clear()
            user.user_permissions.clear()

            table_name = user._meta.db_table
            with connection.cursor() as cursor:
                cursor.execute(f'DELETE FROM "{table_name}" WHERE id = %s', [user_id])

            if log_audit:
                PlatformAuditLog.objects.create(
                    actor=admin_user,
                    action='USER_DELETED',
                    target_type='User',
                    target_id=str(user_id),
                    previous_value={'id': user_id, 'email': user_email},
                    new_value={'deleted': True},
                    reason=reason or 'Deleted by Super Admin',
                    ip_address=ip_address,
                )

    logger.info("Deleted orphaned user account #%s (%s)", user_id, user_email)
    return user_email


def delete_business_and_schema(business, *, admin_user=None, reason: str = '', ip_address: str | None = None) -> dict:
    """
    Permanently delete a business, DROP its PostgreSQL schema + all tenant tables (CASCADE),
    clean up its shared ``public`` references, remove orphaned non-admin owner/member
    user accounts so their email can re-register, remove per-business media, and log audit.
    """
    from django.contrib.auth import get_user_model
    from apps.audit_logs.models import PlatformAuditLog
    from apps.businesses.models import Business, BusinessMembership
    from apps.integrations.models import ChannelConnection, OAuthState
    from apps.subscriptions.models import (
        BillingSettings,
        BusinessSubscription,
        CouponRedemption,
        PaymentAttempt,
        PaymentTransaction,
        SubscriptionAuditLog,
        SubscriptionChange,
        SubscriptionInvoice,
        SubscriptionInvoiceItem,
        SubscriptionNotification,
        SubscriptionUsage,
        SubscriptionUsageEvent,
    )
    from apps.superadmin.models import SupportAccessSession
    from apps.unified_inbox.models import WebhookEvent

    UserModel = get_user_model()
    business_id = business.pk
    business_name = business.name
    business_slug = business.slug
    schema_name = business.schema_name or f"tenant_{business_id}"
    deleted_emails: list[str] = []

    with tenant_schema_context('public'):
        candidate_user_ids = set(
            BusinessMembership.objects.filter(business_id=business_id).values_list('user_id', flat=True)
        )
        if business.owner_id:
            candidate_user_ids.add(business.owner_id)

        with transaction.atomic():
            # 1. Drop the tenant PostgreSQL schema & every table/data in it
            drop_business_schema(schema_name)

            # 2. Detach/delete public-schema references before removing the Business row
            #    so Django's ORM Collector never queries tenant tables absent from `public`.
            PlatformAuditLog.objects.filter(business_id=business_id).update(business=None)
            SupportAccessSession.objects.filter(business_id=business_id).delete()

            tx_ids = list(PaymentTransaction.objects.filter(business_id=business_id).values_list('id', flat=True))
            if tx_ids:
                PaymentAttempt.objects.filter(transaction_id__in=tx_ids).delete()
            PaymentTransaction.objects.filter(business_id=business_id).delete()

            inv_ids = list(SubscriptionInvoice.objects.filter(business_id=business_id).values_list('id', flat=True))
            if inv_ids:
                SubscriptionInvoiceItem.objects.filter(invoice_id__in=inv_ids).delete()

            CouponRedemption.objects.filter(business_id=business_id).delete()
            SubscriptionNotification.objects.filter(business_id=business_id).delete()
            SubscriptionAuditLog.objects.filter(business_id=business_id).delete()
            SubscriptionChange.objects.filter(business_id=business_id).delete()
            SubscriptionUsageEvent.objects.filter(business_id=business_id).delete()
            SubscriptionUsage.objects.filter(business_id=business_id).delete()
            SubscriptionInvoice.objects.filter(business_id=business_id).delete()
            BusinessSubscription.objects.filter(business_id=business_id).delete()
            BillingSettings.objects.filter(business_id=business_id).delete()

            WebhookEvent.objects.filter(business_id=business_id).delete()
            OAuthState.objects.filter(business_id=business_id).delete()
            ChannelConnection.objects.filter(business_id=business_id).delete()
            BusinessMembership.objects.filter(business_id=business_id).delete()

            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM businesses_business WHERE id = %s", [business_id])

            # 3. Delete orphaned non-admin user accounts (e.g. owner/members with no other business)
            #    so their email address is freed up to register again.
            for uid in candidate_user_ids:
                if admin_user is not None and getattr(admin_user, 'pk', None) == uid:
                    continue
                if Business.objects.filter(owner_id=uid).exists():
                    continue
                if BusinessMembership.objects.filter(user_id=uid).exists():
                    continue
                u = UserModel.objects.filter(pk=uid).first()
                if u and not u.is_superuser and not u.is_staff and getattr(u, 'role', '') != 'SUPER_ADMIN':
                    deleted_emails.append(
                        delete_user_account_safely(
                            u,
                            admin_user=admin_user,
                            reason=reason or f'Orphaned by deletion of business {business_name}',
                            ip_address=ip_address,
                            log_audit=False,
                        )
                    )

            PlatformAuditLog.objects.create(
                actor=admin_user,
                action='BUSINESS_DELETED',
                target_type='Business',
                target_id=str(business_id),
                business=None,
                previous_value={
                    'id': business_id,
                    'name': business_name,
                    'slug': business_slug,
                    'schema_name': schema_name,
                    'deleted_user_emails': deleted_emails,
                },
                new_value={'deleted': True, 'schema_dropped': True},
                reason=reason or 'Deleted by Super Admin',
                ip_address=ip_address,
            )

    _cleanup_business_media(business_id)
    return {
        'business_id': business_id,
        'business_name': business_name,
        'schema_name': schema_name,
        'deleted_user_emails': deleted_emails,
    }


def iter_provisioned_businesses():
    """
    Yield every Business with a provisioned PostgreSQL schema inside its own
    ``tenant_schema_context``. Must be called while starting in ``public``.
    """
    from apps.businesses.models import Business

    with tenant_schema_context('public'):
        businesses = list(
            Business.objects.filter(schema_provisioned=True)
            .exclude(schema_name__isnull=True)
            .exclude(schema_name='')
            .select_related('owner')
            .order_by('id')
        )

    for business in businesses:
        with tenant_schema_context(business):
            yield business
