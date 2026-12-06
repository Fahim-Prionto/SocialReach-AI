"""
Core multi-tenant Social Publishing Engine with PostgreSQL row-level lease locking,
idempotency guards, pre-publish cancellation/approval/suspension checks, Meta error classification,
assisted provider reconciliation, and stalled-target recovery.
"""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any, Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostTarget,
    SocialPublishingAttempt,
)
from apps.content_studio.services.account_service import SocialAccountCapabilityService
from apps.content_studio.services.facebook_publishing_service import FacebookPublishingService
from apps.content_studio.services.instagram_publishing_service import InstagramPublishingService
from apps.integrations.services.meta_base_client import MetaAPIError, MetaAmbiguousTimeoutError

logger = logging.getLogger(__name__)

# Meta Graph API error codes indicating rate limit / transient condition
RETRYABLE_META_ERROR_CODES = {1, 2, 4, 17, 32, 341, 613}
# Meta Graph API error codes indicating permanent/auth/payload rejection
TERMINAL_META_ERROR_CODES = {10, 24, 25, 100, 190, 200, 368, 1705, 9004, 9007, 36000, 36001, 36003}


def classify_publish_exception(exc: Exception) -> tuple[str, str, str]:
    """
    Returns (dispatch_outcome, error_code, error_message) for a publishing failure.
    Never retries ambiguous timeouts or definite validation/permission rejections.
    """
    if isinstance(exc, MetaAmbiguousTimeoutError):
        return (
            SocialPostTarget.DispatchOutcome.UNKNOWN,
            'AMBIGUOUS_TIMEOUT',
            str(exc),
        )
    if isinstance(exc, ValidationError):
        return (
            SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE,
            'VALIDATION_ERROR',
            '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc),
        )
    if isinstance(exc, MetaAPIError):
        msg_str = str(exc)
        sub = getattr(exc, 'error_subcode', 0) or 0
        # Specific Instagram Content Publishing subcodes
        if sub == 2207042 or exc.error_code == 9:
            return (SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE, 'META_IG_QUOTA_LIMIT', msg_str)
        if sub == 2207051:
            return (SocialPostTarget.DispatchOutcome.REJECTED, 'META_IG_ACTION_BLOCKED', msg_str)
        if sub == 2207050 or exc.error_code == 25:
            return (SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE, 'META_IG_ACCOUNT_RESTRICTED', msg_str)
        if sub in (2207006, 2207008):
            return (SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE, f'META_CONTAINER_{sub}', msg_str)
        if exc.error_code == 190 or exc.status_code == 401:
            return (SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE, 'META_TOKEN_EXPIRED', msg_str)

        code_str = f"META_{exc.error_code or exc.status_code}"
        if exc.error_code in RETRYABLE_META_ERROR_CODES or exc.status_code in (429, 500, 502, 503, 504):
            return (SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE, code_str, msg_str)
        if exc.error_code in TERMINAL_META_ERROR_CODES or exc.status_code in (400, 401, 403, 404):
            outcome = (
                SocialPostTarget.DispatchOutcome.REJECTED
                if exc.status_code in (400, 403)
                else SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE
            )
            return (outcome, code_str, msg_str)
        if exc.status_code == 0:
            return (SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE, code_str, msg_str)
        return (SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE, code_str, msg_str)

    return (
        SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE,
        type(exc).__name__.upper()[:90],
        str(exc),
    )


class SocialPublishingService:
    """Coordinates atomic claiming, permission/approval gating, Meta dispatch, retries, and reconciliation."""

    LEASE_DURATION_SECONDS = 180
    RETRY_BASE_SECONDS = 60

    @classmethod
    def _ensure_business_can_publish(cls, business) -> None:
        if not business.is_active or business.status in ('REJECTED', 'SUSPENDED'):
            raise ValidationError("Business account is suspended or inactive; social publishing is blocked.")
        studio_settings = ContentStudioSettings.for_business(business)
        if studio_settings.is_publishing_suspended:
            reason = studio_settings.suspension_reason or 'Publishing suspended by Super Admin.'
            raise ValidationError(f"Content Studio publishing is suspended: {reason}")

    @classmethod
    def _verify_approval_freshness(cls, post: SocialPost) -> None:
        if not post.requires_approval:
            return
        if post.approval_status != SocialPost.ApprovalStatus.APPROVED:
            raise ValidationError("Approval is required or was invalidated by a recent edit.")
        has_version_approval = SocialPostApproval.objects.filter(
            post=post,
            action=SocialPostApproval.Action.APPROVED,
            content_version_reviewed=post.content_version,
        ).exists()
        if not has_version_approval:
            raise ValidationError(
                f"Content version v{post.content_version} has not been approved; re-approval required."
            )

    @classmethod
    def _update_connection_health_on_error(cls, connection, err_code: str, err_msg: str) -> None:
        if err_code in ('META_TOKEN_EXPIRED', 'META_190'):
            meta = dict(connection.metadata or {})
            meta['reauth_required'] = True
            connection.metadata = meta
            connection.mark_error()
            connection.save(update_fields=['status', 'metadata'])
        elif err_code in ('META_IG_ACCOUNT_RESTRICTED', 'META_25'):
            meta = dict(connection.metadata or {})
            meta['account_unavailable'] = True
            meta['unavailable_reason'] = err_msg[:300]
            connection.metadata = meta
            connection.save(update_fields=['metadata'])

    @classmethod
    def sync_parent_post_status(cls, post: SocialPost) -> str:
        """
        Recomputes overall SocialPost.status from its independent SocialPostTarget records cleanly.
        Never invalidates or masks already PUBLISHED targets when sibling targets fail or cancel.
        """
        targets = list(post.targets.all())
        if not targets:
            return post.status

        statuses = [t.status for t in targets]

        if post.status == SocialPost.Status.CANCELLED:
            # Cancelled parent with an already-published target becomes PARTIALLY_PUBLISHED honestly
            if any(s == SocialPostTarget.TargetStatus.PUBLISHED for s in statuses):
                new_status = SocialPost.Status.PARTIALLY_PUBLISHED
            else:
                return post.status
        elif any(
            s in (SocialPostTarget.TargetStatus.PUBLISHING, SocialPostTarget.TargetStatus.SCHEDULED)
            for s in statuses
        ):
            if any(s == SocialPostTarget.TargetStatus.PUBLISHING for s in statuses) or any(
                s == SocialPostTarget.TargetStatus.PUBLISHED for s in statuses
            ):
                new_status = SocialPost.Status.PUBLISHING
            else:
                new_status = SocialPost.Status.SCHEDULED
        elif all(s == SocialPostTarget.TargetStatus.PUBLISHED for s in statuses):
            new_status = SocialPost.Status.PUBLISHED
        elif any(s == SocialPostTarget.TargetStatus.PUBLISHED for s in statuses):
            new_status = SocialPost.Status.PARTIALLY_PUBLISHED
        elif all(s == SocialPostTarget.TargetStatus.CANCELLED for s in statuses):
            new_status = SocialPost.Status.CANCELLED
        elif any(s == SocialPostTarget.TargetStatus.FAILED for s in statuses):
            new_status = SocialPost.Status.FAILED
        else:
            new_status = post.status

        if new_status != post.status:
            update_fields = ['status', 'updated_at']
            post.status = new_status
            if (
                new_status in (SocialPost.Status.PUBLISHED, SocialPost.Status.PARTIALLY_PUBLISHED)
                and not post.published_at
            ):
                post.published_at = timezone.now()
                update_fields.append('published_at')
            post.save(update_fields=update_fields)
        return new_status

    @classmethod
    def validate_post_ready_for_publish(cls, post: SocialPost) -> list[SocialPostTarget]:
        cls._ensure_business_can_publish(post.business)
        from apps.subscriptions.services.entitlement_service import SubscriptionEntitlementService
        ent_check = SubscriptionEntitlementService.check_entitlement(post.business, 'monthly_social_posts')
        if not ent_check.allowed:
            raise ValidationError(ent_check.reason)
        if post.status == SocialPost.Status.CANCELLED:
            raise ValidationError("Cancelled posts cannot be published.")
        cls._verify_approval_freshness(post)
        targets = list(post.targets.select_related('channel_connection').all())
        if not targets:
            raise ValidationError("Select at least one connected Facebook or Instagram target account.")

        eligible_targets = []
        for target in targets:
            if target.status in (
                SocialPostTarget.TargetStatus.PUBLISHED,
                SocialPostTarget.TargetStatus.CANCELLED,
            ):
                continue
            cap = SocialAccountCapabilityService.evaluate_connection(target.channel_connection)
            if not cap.can_publish:
                raise ValidationError(
                    f"{target.channel_connection.display_name} ({target.platform}) cannot publish: {cap.reason}"
                )
            eligible_targets.append(target)

        if not eligible_targets:
            raise ValidationError("No unpublished targets remain to publish on this post.")
        return eligible_targets

    @classmethod
    def publish_now(
        cls,
        post: SocialPost,
        actor=None,
        execute_sync: bool = True,
        worker_id: str = 'publish-now',
    ) -> list[dict[str, Any]]:
        """
        Prepares eligible unpublished targets for immediate publishing cleanly without repeating
        any already PUBLISHED, CANCELLED, or UNKNOWN target.
        """
        claimed: list[tuple[int, str]] = []
        now = timezone.now()

        with transaction.atomic():
            locked_post = SocialPost.objects.select_for_update(of=('self',)).get(pk=post.pk)
            eligible = cls.validate_post_ready_for_publish(locked_post)
            locked_post.status = SocialPost.Status.PUBLISHING
            locked_post.save(update_fields=['status', 'updated_at'])

            SocialPostEvent.objects.create(
                business=locked_post.business,
                post=locked_post,
                actor=actor,
                event_type=SocialPostEvent.EventType.PUBLISHING_STARTED,
                details={'mode': 'immediate', 'target_count': len(eligible)},
            )

            for t in eligible:
                target = SocialPostTarget.objects.select_for_update(of=('self',)).get(pk=t.pk)
                if target.status in (
                    SocialPostTarget.TargetStatus.PUBLISHED,
                    SocialPostTarget.TargetStatus.PUBLISHING,
                    SocialPostTarget.TargetStatus.CANCELLED,
                ) or target.provider_post_id:
                    continue
                if target.dispatch_outcome == SocialPostTarget.DispatchOutcome.UNKNOWN:
                    continue
                token = uuid.uuid4().hex
                target.status = SocialPostTarget.TargetStatus.PUBLISHING
                target.locked_at = now
                target.locked_by = worker_id[:120]
                target.lease_expires_at = now + timedelta(seconds=cls.LEASE_DURATION_SECONDS)
                target.processing_token = token
                target.scheduled_at = target.scheduled_at or now
                if not target.idempotency_key:
                    target.idempotency_key = (
                        f"sr-cs-{target.business_id}-{locked_post.id}-{target.id}-v{locked_post.content_version}"
                    )
                target.save(
                    update_fields=[
                        'status', 'locked_at', 'locked_by', 'lease_expires_at',
                        'processing_token', 'scheduled_at', 'idempotency_key', 'updated_at',
                    ]
                )
                claimed.append((target.id, token))

        if not execute_sync:
            return [{'target_id': tid, 'processing_token': tok, 'queued': True} for tid, tok in claimed]

        results = []
        for tid, tok in claimed:
            results.append(cls.dispatch_claimed_target(tid, tok, actor=actor))
        return results

    @classmethod
    def claim_due_targets(cls, limit: int = 25, worker_id: str = 'celery-beat') -> list[tuple[int, str]]:
        """
        Atomically claims scheduled/retry-due targets using PostgreSQL FOR UPDATE SKIP LOCKED.
        """
        now = timezone.now()
        lease_until = now + timedelta(seconds=cls.LEASE_DURATION_SECONDS)
        claimed: list[tuple[int, str]] = []

        with transaction.atomic():
            due_qs = (
                SocialPostTarget.objects.select_for_update(of=('self',), skip_locked=True)
                .filter(
                    status=SocialPostTarget.TargetStatus.SCHEDULED,
                    provider_post_id='',
                )
                .exclude(dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN)
                .filter(scheduled_at__lte=now)
                .order_by('scheduled_at', 'id')[:limit]
            )
            targets = list(due_qs)
            for target in targets:
                if target.next_retry_at and target.next_retry_at > now:
                    continue
                token = uuid.uuid4().hex
                target.status = SocialPostTarget.TargetStatus.PUBLISHING
                target.locked_at = now
                target.locked_by = worker_id[:120]
                target.lease_expires_at = lease_until
                target.processing_token = token
                if not target.idempotency_key:
                    target.idempotency_key = (
                        f"sr-cs-{target.business_id}-{target.post_id}-{target.id}-v{target.post.content_version}"
                    )
                target.save(
                    update_fields=[
                        'status', 'locked_at', 'locked_by', 'lease_expires_at',
                        'processing_token', 'idempotency_key', 'updated_at',
                    ]
                )
                claimed.append((target.id, token))

        return claimed

    @classmethod
    def dispatch_claimed_target(cls, target_id: int, processing_token: str, actor=None) -> dict[str, Any]:
        """
        Executes publishing for a single already-claimed target, serializing against concurrent
        SocialPost edits inside the pre-publish lock and verifying processing_token again on write-back.
        """
        attempt_id: Optional[int] = None
        attempt_no = 1
        platform = ''

        with transaction.atomic():
            target = (
                SocialPostTarget.objects.select_for_update(of=('self',))
                .select_related('business', 'channel_connection')
                .get(pk=target_id)
            )
            post = SocialPost.objects.select_for_update(of=('self',)).get(pk=target.post_id)

            if target.processing_token != processing_token or target.status != SocialPostTarget.TargetStatus.PUBLISHING:
                return {'target_id': target_id, 'skipped': True, 'reason': 'Lock token mismatch or status changed.'}

            if target.lease_expires_at and target.lease_expires_at < timezone.now():
                return {'target_id': target_id, 'skipped': True, 'reason': 'Worker processing lease has already expired.'}

            if target.provider_post_id:
                target.status = SocialPostTarget.TargetStatus.PUBLISHED
                target.dispatch_outcome = SocialPostTarget.DispatchOutcome.ACCEPTED
                target.lease_expires_at = None
                target.processing_token = ''
                target.save(update_fields=['status', 'dispatch_outcome', 'lease_expires_at', 'processing_token', 'updated_at'])
                cls.sync_parent_post_status(post)
                return {'target_id': target_id, 'status': 'ALREADY_PUBLISHED', 'provider_post_id': target.provider_post_id}

            if post.status == SocialPost.Status.CANCELLED:
                target.status = SocialPostTarget.TargetStatus.CANCELLED
                target.cancelled_at = timezone.now()
                target.lease_expires_at = None
                target.processing_token = ''
                target.save(update_fields=['status', 'cancelled_at', 'lease_expires_at', 'processing_token', 'updated_at'])
                SocialPostEvent.objects.create(
                    business=target.business,
                    post=post,
                    target=target,
                    actor=actor,
                    event_type=SocialPostEvent.EventType.CANCELLED,
                    details={'reason': 'Aborted pre-publish because post was cancelled.'},
                )
                cls.sync_parent_post_status(post)
                return {'target_id': target_id, 'status': 'CANCELLED'}

            # Enforce suspension, approval freshness (version check), and live permissions at actual dispatch time
            gate_error: Optional[Exception] = None
            try:
                cls._ensure_business_can_publish(target.business)
                cls._verify_approval_freshness(post)
                cap = SocialAccountCapabilityService.evaluate_connection(target.channel_connection)
                if not cap.can_publish:
                    raise ValidationError(cap.reason or "Connected social account lacks publishing permission.")
            except Exception as exc:
                gate_error = exc

            last_attempt = target.attempts.order_by('-attempt_number').first()
            attempt_no = (last_attempt.attempt_number + 1) if last_attempt else 1
            attempt = SocialPublishingAttempt.objects.create(
                business=target.business,
                target=target,
                attempt_number=attempt_no,
                attempt_identifier=f"t{target.id}-a{attempt_no}-{uuid.uuid4().hex[:8]}",
                processing_token=processing_token,
                lease_expiration=target.lease_expires_at,
                request_context={
                    'platform': target.platform,
                    'media_format': target.media_format,
                    'idempotency_key': target.idempotency_key,
                    'content_version': post.content_version,
                },
            )
            attempt_id = attempt.id
            platform = target.platform

            if gate_error is not None:
                outcome, err_code, err_msg = classify_publish_exception(gate_error)
                now = timezone.now()
                target.status = SocialPostTarget.TargetStatus.FAILED
                target.dispatch_outcome = outcome
                target.error_code = err_code
                target.error_message = err_msg
                target.failed_at = now
                target.attempt_count = attempt_no
                target.lease_expires_at = None
                target.processing_token = ''
                target.save()
                attempt.outcome = outcome
                attempt.retry_decision = SocialPublishingAttempt.RetryDecision.DO_NOT_RETRY
                attempt.error_code = err_code
                attempt.error_message = err_msg
                attempt.completed_at = now
                attempt.save()
                SocialPostEvent.objects.create(
                    business=target.business,
                    post=post,
                    target=target,
                    actor=actor,
                    event_type=SocialPostEvent.EventType.FAILED,
                    details={'error_code': err_code, 'error': err_msg, 'stage': 'pre_publish_gate'},
                )
                cls.sync_parent_post_status(post)
                return {'target_id': target_id, 'status': 'FAILED', 'error': err_msg}

        # Execute external Meta Graph API call OUTSIDE database transaction lock
        publish_result: Optional[dict[str, Any]] = None
        dispatch_exc: Optional[Exception] = None
        try:
            fresh_target = SocialPostTarget.objects.select_related('post', 'channel_connection').get(pk=target_id)
            if platform == SocialPostTarget.Platform.FACEBOOK:
                publish_result = FacebookPublishingService.publish_target(fresh_target)
            elif platform == SocialPostTarget.Platform.INSTAGRAM:
                publish_result = InstagramPublishingService.publish_target(fresh_target)
            else:
                raise ValidationError(f"Unsupported platform: {platform}")
        except Exception as exc:
            dispatch_exc = exc

        # Record final state atomically — re-verify token so stale expired worker cannot clobber newer state
        now = timezone.now()
        with transaction.atomic():
            target = (
                SocialPostTarget.objects.select_for_update(of=('self',))
                .select_related('post', 'business', 'channel_connection')
                .get(pk=target_id)
            )
            attempt = SocialPublishingAttempt.objects.get(pk=attempt_id)

            if target.processing_token != processing_token or target.status != SocialPostTarget.TargetStatus.PUBLISHING:
                attempt.error_message = (
                    (attempt.error_message + ' | ' if attempt.error_message else '')
                    + 'Ignored late completion due to stale processing_token / superseded lease.'
                )
                attempt.completed_at = now
                attempt.save(update_fields=['error_message', 'completed_at'])
                return {'target_id': target.id, 'skipped': True, 'reason': 'Stale processing token on completion.'}

            if dispatch_exc is None and publish_result is not None:
                resp_snapshot = dict(publish_result.get('provider_response') or {})
                fc_warn = publish_result.get('first_comment_warning', '')
                if fc_warn:
                    resp_snapshot['first_comment_warning'] = fc_warn

                target.status = SocialPostTarget.TargetStatus.PUBLISHED
                target.dispatch_outcome = SocialPostTarget.DispatchOutcome.ACCEPTED
                target.provider_post_id = publish_result.get('provider_post_id', '')
                target.provider_container_id = publish_result.get('provider_container_id', target.provider_container_id)
                target.provider_permalink = publish_result.get('provider_permalink', '')
                target.provider_response = resp_snapshot
                target.published_at = now
                target.attempt_count = attempt_no
                target.error_code = ''
                target.error_message = ''
                target.lease_expires_at = None
                target.processing_token = ''
                target.save()

                attempt.outcome = SocialPostTarget.DispatchOutcome.ACCEPTED
                attempt.retry_decision = SocialPublishingAttempt.RetryDecision.COMPLETED
                attempt.provider_post_id = target.provider_post_id
                attempt.provider_container_id = target.provider_container_id
                attempt.provider_response_reference = target.provider_permalink
                attempt.completed_at = now
                attempt.save()

                SocialPostEvent.objects.create(
                    business=target.business,
                    post=target.post,
                    target=target,
                    actor=actor,
                    event_type=SocialPostEvent.EventType.PUBLISHED,
                    details={
                        'platform': target.platform,
                        'provider_post_id': target.provider_post_id,
                        'permalink': target.provider_permalink,
                        'first_comment_warning': fc_warn,
                        'attempt_number': attempt_no,
                    },
                )
                cls.sync_parent_post_status(target.post)
                return {
                    'target_id': target.id,
                    'status': 'PUBLISHED',
                    'provider_post_id': target.provider_post_id,
                    'provider_permalink': target.provider_permalink,
                }

            # Failure path
            assert dispatch_exc is not None
            outcome, err_code, err_msg = classify_publish_exception(dispatch_exc)
            cls._update_connection_health_on_error(target.channel_connection, err_code, err_msg)

            target.attempt_count = attempt_no
            target.error_code = err_code
            target.error_message = err_msg
            target.lease_expires_at = None
            target.processing_token = ''

            if outcome == SocialPostTarget.DispatchOutcome.UNKNOWN:
                # Ambiguous timeout — NEVER auto-retry; preserve attempt/container IDs for reconciliation
                target.status = SocialPostTarget.TargetStatus.PUBLISHING
                target.dispatch_outcome = outcome
                target.save()

                attempt.outcome = outcome
                attempt.retry_decision = SocialPublishingAttempt.RetryDecision.RECONCILE_REQUIRED
                attempt.provider_container_id = target.provider_container_id
                attempt.error_code = err_code
                attempt.error_message = err_msg
                attempt.completed_at = now
                attempt.save()

                SocialPostEvent.objects.create(
                    business=target.business,
                    post=target.post,
                    target=target,
                    actor=actor,
                    event_type=SocialPostEvent.EventType.UNKNOWN_OUTCOME,
                    details={
                        'error_code': err_code,
                        'error': err_msg,
                        'attempt_number': attempt_no,
                        'attempt_identifier': attempt.attempt_identifier,
                        'reconcile_required': True,
                    },
                )
                cls.sync_parent_post_status(target.post)
                return {'target_id': target.id, 'status': 'UNKNOWN', 'error': err_msg}

            if outcome == SocialPostTarget.DispatchOutcome.RETRYABLE_FAILURE and attempt_no < target.max_retries:
                backoff_seconds = cls.RETRY_BASE_SECONDS * (2 ** (attempt_no - 1))
                next_retry = now + timedelta(seconds=backoff_seconds)
                target.status = SocialPostTarget.TargetStatus.SCHEDULED
                target.dispatch_outcome = outcome
                target.next_retry_at = next_retry
                target.scheduled_at = next_retry
                target.save()

                attempt.outcome = outcome
                attempt.retry_decision = SocialPublishingAttempt.RetryDecision.RETRY
                attempt.error_code = err_code
                attempt.error_message = err_msg
                attempt.completed_at = now
                attempt.save()

                SocialPostEvent.objects.create(
                    business=target.business,
                    post=target.post,
                    target=target,
                    actor=actor,
                    event_type=SocialPostEvent.EventType.RETRY_SCHEDULED,
                    details={
                        'error_code': err_code,
                        'error': err_msg,
                        'attempt_number': attempt_no,
                        'next_retry_at': next_retry.isoformat(),
                    },
                )
                cls.sync_parent_post_status(target.post)
                return {'target_id': target.id, 'status': 'RETRY_SCHEDULED', 'error': err_msg}

            # Terminal failure or exhausted retries
            target.status = SocialPostTarget.TargetStatus.FAILED
            target.dispatch_outcome = outcome
            target.failed_at = now
            target.save()

            attempt.outcome = outcome
            attempt.retry_decision = SocialPublishingAttempt.RetryDecision.DO_NOT_RETRY
            attempt.error_code = err_code
            attempt.error_message = err_msg
            attempt.completed_at = now
            attempt.save()

            SocialPostEvent.objects.create(
                business=target.business,
                post=target.post,
                target=target,
                actor=actor,
                event_type=SocialPostEvent.EventType.FAILED,
                details={'error_code': err_code, 'error': err_msg, 'attempt_number': attempt_no},
            )
            cls.sync_parent_post_status(target.post)
            return {'target_id': target.id, 'status': 'FAILED', 'error': err_msg}

    @classmethod
    def reconcile_unknown_target(cls, target: SocialPostTarget, actor=None) -> dict[str, Any]:
        """
        Attempts read-only Meta provider lookup for an UNKNOWN-outcome target.
        If confirmed published externally, promotes target to PUBLISHED without re-posting.
        Never fabricates a provider_post_id.
        """
        if target.dispatch_outcome != SocialPostTarget.DispatchOutcome.UNKNOWN:
            return {'reconciled': False, 'reason': 'Target is not in UNKNOWN state.'}

        if target.platform == SocialPostTarget.Platform.FACEBOOK:
            lookup = FacebookPublishingService.reconcile_recent_feed_post(target)
        elif target.platform == SocialPostTarget.Platform.INSTAGRAM:
            lookup = InstagramPublishingService.reconcile_container_or_recent_media(target)
        else:
            return {'reconciled': False, 'reason': f"Unsupported platform: {target.platform}"}

        if not lookup.get('found') or not lookup.get('provider_post_id'):
            return {'reconciled': False, 'lookup': lookup}

        return cls.resolve_unknown_target_manually(
            target=target,
            resolution='CONFIRM_PUBLISHED',
            provider_post_id=str(lookup['provider_post_id']),
            provider_permalink=str(lookup.get('provider_permalink', '')),
            notes='Automatically matched via read-only Meta provider lookup.',
            actor=actor,
        )

    @classmethod
    @transaction.atomic
    def resolve_unknown_target_manually(
        cls,
        *,
        target: SocialPostTarget,
        resolution: str,
        provider_post_id: str = '',
        provider_permalink: str = '',
        notes: str = '',
        actor=None,
        requeue: bool = False,
    ) -> dict[str, Any]:
        """
        Authorized audited manual resolution for UNKNOWN targets:
        - CONFIRM_PUBLISHED: binds confirmed external post ID and marks PUBLISHED cleanly.
        - CONFIRM_NOT_PUBLISHED: clears UNKNOWN flag (either marks FAILED or requeues safely).
        """
        locked = (
            SocialPostTarget.objects.select_for_update(of=('self',))
            .select_related('post', 'business')
            .get(pk=target.pk)
        )
        if locked.dispatch_outcome != SocialPostTarget.DispatchOutcome.UNKNOWN:
            raise ValidationError("Only UNKNOWN-outcome targets can undergo reconciliation resolution.")

        now = timezone.now()
        last_attempt = locked.attempts.order_by('-attempt_number').first()

        if resolution == 'CONFIRM_PUBLISHED':
            clean_pid = (provider_post_id or '').strip()
            if not clean_pid:
                raise ValidationError("A real external Meta provider post ID is required to confirm publication.")
            locked.status = SocialPostTarget.TargetStatus.PUBLISHED
            locked.dispatch_outcome = SocialPostTarget.DispatchOutcome.ACCEPTED
            locked.provider_post_id = clean_pid
            locked.provider_permalink = (provider_permalink or '').strip()
            locked.published_at = locked.published_at or now
            locked.error_code = ''
            locked.error_message = ''
            locked.lease_expires_at = None
            locked.processing_token = ''
            locked.save()

            if last_attempt:
                last_attempt.outcome = SocialPostTarget.DispatchOutcome.ACCEPTED
                last_attempt.retry_decision = SocialPublishingAttempt.RetryDecision.COMPLETED
                last_attempt.provider_post_id = clean_pid
                last_attempt.provider_response_reference = locked.provider_permalink
                last_attempt.completed_at = last_attempt.completed_at or now
                last_attempt.save()

            SocialPostEvent.objects.create(
                business=locked.business,
                post=locked.post,
                target=locked,
                actor=actor,
                event_type=SocialPostEvent.EventType.RECOVERY,
                details={
                    'resolution': 'CONFIRM_PUBLISHED',
                    'provider_post_id': clean_pid,
                    'notes': notes,
                },
            )
            cls.sync_parent_post_status(locked.post)
            return {'reconciled': True, 'status': 'PUBLISHED', 'provider_post_id': clean_pid}

        elif resolution == 'CONFIRM_NOT_PUBLISHED':
            if requeue:
                cls.retry_target(locked, actor=actor, confirm_not_published=True)
                return {'reconciled': True, 'status': 'SCHEDULED'}
            locked.status = SocialPostTarget.TargetStatus.FAILED
            locked.dispatch_outcome = SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE
            locked.failed_at = now
            locked.error_code = 'RECONCILED_NOT_PUBLISHED'
            locked.error_message = notes or 'Confirmed not published on Meta during manual reconciliation.'
            locked.lease_expires_at = None
            locked.processing_token = ''
            locked.save()
            if last_attempt:
                last_attempt.outcome = SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE
                last_attempt.retry_decision = SocialPublishingAttempt.RetryDecision.DO_NOT_RETRY
                last_attempt.completed_at = last_attempt.completed_at or now
                last_attempt.save()
            SocialPostEvent.objects.create(
                business=locked.business,
                post=locked.post,
                target=locked,
                actor=actor,
                event_type=SocialPostEvent.EventType.RECOVERY,
                details={'resolution': 'CONFIRM_NOT_PUBLISHED', 'notes': notes},
            )
            cls.sync_parent_post_status(locked.post)
            return {'reconciled': True, 'status': 'FAILED'}

        raise ValidationError(f"Unsupported reconciliation resolution '{resolution}'.")

    @classmethod
    def retry_target(cls, target: SocialPostTarget, actor=None, confirm_not_published: bool = False) -> SocialPostTarget:
        """
        Manually retries an eligible FAILED target (or an UNKNOWN target only when operator
        explicitly confirms no duplicate post exists on Meta).
        """
        with transaction.atomic():
            locked = (
                SocialPostTarget.objects.select_for_update(of=('self',))
                .select_related('post', 'business', 'channel_connection')
                .get(pk=target.pk)
            )
            cls._ensure_business_can_publish(locked.business)
            if locked.status == SocialPostTarget.TargetStatus.PUBLISHED or locked.provider_post_id:
                raise ValidationError("Target is already published and cannot be retried.")
            if locked.status == SocialPostTarget.TargetStatus.CANCELLED:
                raise ValidationError("Cancelled targets cannot be retried.")
            if locked.dispatch_outcome == SocialPostTarget.DispatchOutcome.UNKNOWN and not confirm_not_published:
                raise ValidationError(
                    "This target has an UNKNOWN provider outcome after timeout. Confirm on Facebook/Instagram "
                    "that no duplicate post was created before overriding reconciliation."
                )
            cls._verify_approval_freshness(locked.post)

            cap = SocialAccountCapabilityService.evaluate_connection(locked.channel_connection)
            if not cap.can_publish:
                raise ValidationError(f"Cannot retry: {cap.reason}")

            now = timezone.now()
            locked.status = SocialPostTarget.TargetStatus.SCHEDULED
            locked.dispatch_outcome = SocialPostTarget.DispatchOutcome.NONE
            locked.next_retry_at = now
            locked.scheduled_at = now
            locked.failed_at = None
            locked.error_code = ''
            locked.error_message = ''
            locked.lease_expires_at = None
            locked.processing_token = ''
            if locked.attempt_count >= locked.max_retries:
                locked.max_retries = locked.attempt_count + 1
            locked.save()

            SocialPostEvent.objects.create(
                business=locked.business,
                post=locked.post,
                target=locked,
                actor=actor,
                event_type=SocialPostEvent.EventType.RETRY_SCHEDULED,
                details={'manual_retry': True, 'confirm_not_published': confirm_not_published},
            )
            cls.sync_parent_post_status(locked.post)
            return locked

    @classmethod
    def recover_stalled_targets(cls, now=None) -> dict[str, int]:
        """
        Reclaims targets whose processing lease genuinely expired without completing,
        excluding UNKNOWN outcomes, PUBLISHED targets, and CANCELLED posts.
        """
        now = now or timezone.now()
        recovered = 0
        marked_failed = 0

        with transaction.atomic():
            stalled = list(
                SocialPostTarget.objects.select_for_update(of=('self',), skip_locked=True)
                .filter(
                    status=SocialPostTarget.TargetStatus.PUBLISHING,
                    provider_post_id='',
                    lease_expires_at__isnull=False,
                    lease_expires_at__lt=now,
                )
                .exclude(dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN)
                .exclude(post__status=SocialPost.Status.CANCELLED)
                .select_related('post', 'business')
            )

            for target in stalled:
                target.lease_expires_at = None
                target.processing_token = ''
                if target.attempt_count < target.max_retries:
                    target.status = SocialPostTarget.TargetStatus.SCHEDULED
                    target.next_retry_at = now
                    target.scheduled_at = now
                    target.save(
                        update_fields=[
                            'status', 'next_retry_at', 'scheduled_at',
                            'lease_expires_at', 'processing_token', 'updated_at',
                        ]
                    )
                    recovered += 1
                    action = 'requeued'
                else:
                    target.status = SocialPostTarget.TargetStatus.FAILED
                    target.dispatch_outcome = SocialPostTarget.DispatchOutcome.TERMINAL_FAILURE
                    target.error_code = 'LEASE_EXPIRED_MAX_RETRIES'
                    target.error_message = 'Worker lease expired after maximum retry attempts.'
                    target.failed_at = now
                    target.save()
                    marked_failed += 1
                    action = 'marked_failed'

                SocialPostEvent.objects.create(
                    business=target.business,
                    post=target.post,
                    target=target,
                    event_type=SocialPostEvent.EventType.RECOVERY,
                    details={'action': action, 'attempt_count': target.attempt_count},
                )
                cls.sync_parent_post_status(target.post)

        unknown_count = SocialPostTarget.objects.filter(
            status=SocialPostTarget.TargetStatus.PUBLISHING,
            dispatch_outcome=SocialPostTarget.DispatchOutcome.UNKNOWN,
        ).count()

        return {
            'recovered': recovered,
            'marked_failed': marked_failed,
            'unknown_awaiting_reconciliation': unknown_count,
        }
