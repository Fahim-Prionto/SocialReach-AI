"""
Content Scheduling Service managing timezone normalization, scheduling, rescheduling,
drag-and-drop calendar moves, and pre-publish cancellation.
Preserves partial multi-platform successes cleanly.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostTarget,
)
from apps.content_studio.services.account_service import SocialAccountCapabilityService
from apps.content_studio.services.content_service import ContentComposerService


class ContentSchedulingService:
    """Manages post scheduling, rescheduling, timezone handling, and cancellation."""

    @staticmethod
    def normalize_scheduled_datetime(scheduled_dt: datetime, tz_name: str = 'UTC') -> datetime:
        if not scheduled_dt:
            raise ValidationError("Scheduled date and time are required.")
        try:
            tz = ZoneInfo(tz_name or 'UTC')
        except (ZoneInfoNotFoundError, Exception) as exc:
            raise ValidationError(f"Invalid timezone '{tz_name}'.") from exc

        if timezone.is_naive(scheduled_dt):
            local_dt = scheduled_dt.replace(tzinfo=tz)
        else:
            local_dt = scheduled_dt
        return local_dt.astimezone(ZoneInfo('UTC'))

    @classmethod
    def _validate_not_suspended_and_approved(cls, post: SocialPost) -> None:
        if not post.business.is_active or post.business.status in ('REJECTED', 'SUSPENDED'):
            raise ValidationError("Business is inactive or suspended.")
        studio_settings = ContentStudioSettings.for_business(post.business)
        if studio_settings.is_publishing_suspended:
            raise ValidationError("Content Studio publishing is currently suspended by Super Admin.")
        if post.requires_approval:
            if post.approval_status != SocialPost.ApprovalStatus.APPROVED:
                raise ValidationError("Posts requiring approval must be approved before scheduling.")
            has_ver_app = SocialPostApproval.objects.filter(
                post=post,
                action=SocialPostApproval.Action.APPROVED,
                content_version_reviewed=post.content_version,
            ).exists()
            if not has_ver_app:
                raise ValidationError("Latest content version requires re-approval before scheduling.")

    @classmethod
    @transaction.atomic
    def schedule_post(
        cls,
        *,
        post: SocialPost,
        scheduled_at: datetime,
        tz_name: Optional[str] = None,
        user=None,
    ) -> SocialPost:
        locked = SocialPost.objects.select_for_update(of=('self',)).get(pk=post.pk)
        if locked.status in (
            SocialPost.Status.PUBLISHED,
            SocialPost.Status.PUBLISHING,
            SocialPost.Status.CANCELLED,
        ):
            raise ValidationError("Fully published, actively publishing, or cancelled posts cannot be scheduled.")

        cls._validate_not_suspended_and_approved(locked)
        effective_tz = tz_name or locked.timezone or locked.business.timezone or 'UTC'
        utc_dt = cls.normalize_scheduled_datetime(scheduled_at, effective_tz)

        if utc_dt < timezone.now() - timedelta(seconds=30):
            raise ValidationError("Scheduled time cannot be in the past.")

        targets = list(locked.targets.select_related('channel_connection').prefetch_related('media_assets').all())
        if not targets:
            raise ValidationError("Add at least one target account before scheduling.")

        eligible_targets = []
        for target in targets:
            if target.status in (
                SocialPostTarget.TargetStatus.PUBLISHED,
                SocialPostTarget.TargetStatus.CANCELLED,
            ):
                continue
            if target.dispatch_outcome == SocialPostTarget.DispatchOutcome.UNKNOWN:
                raise ValidationError(
                    f"Target '{target.channel_connection.display_name}' has an UNKNOWN outcome awaiting reconciliation."
                )
            cap = SocialAccountCapabilityService.evaluate_connection(target.channel_connection)
            if not cap.can_publish:
                raise ValidationError(
                    f"{target.channel_connection.display_name} ({target.platform}) cannot publish: {cap.reason}"
                )
            ContentComposerService.validate_platform_content(
                platform=target.platform,
                caption=target.effective_caption,
                hashtags=target.effective_hashtags,
                media_format=target.media_format,
                assets=list(target.media_assets.all()),
                link_url=target.link_url or locked.link_url,
            )
            eligible_targets.append(target)

        if not eligible_targets:
            raise ValidationError("No unpublished targets remain to schedule on this post.")

        previous_dt = locked.scheduled_at.isoformat() if locked.scheduled_at else None
        event_type = (
            SocialPostEvent.EventType.RESCHEDULED
            if locked.status == SocialPost.Status.SCHEDULED
            else SocialPostEvent.EventType.SCHEDULED
        )

        # Preserve PARTIALLY_PUBLISHED visibility if any target was already published; else SCHEDULED
        has_published = any(t.status == SocialPostTarget.TargetStatus.PUBLISHED for t in targets)
        locked.scheduled_at = utc_dt
        locked.timezone = effective_tz
        locked.status = SocialPost.Status.PUBLISHING if has_published else SocialPost.Status.SCHEDULED
        locked.updated_by = user
        locked.save(update_fields=['scheduled_at', 'timezone', 'status', 'updated_by', 'updated_at'])

        for target in eligible_targets:
            target.status = SocialPostTarget.TargetStatus.SCHEDULED
            target.scheduled_at = utc_dt
            target.next_retry_at = None
            target.save(update_fields=['status', 'scheduled_at', 'next_retry_at', 'updated_at'])

        SocialPostEvent.objects.create(
            business=locked.business,
            post=locked,
            actor=user,
            event_type=event_type,
            details={
                'previous_scheduled_at': previous_dt,
                'scheduled_at': utc_dt.isoformat(),
                'timezone': effective_tz,
                'targets_scheduled': len(eligible_targets),
            },
        )
        return locked

    @classmethod
    @transaction.atomic
    def reschedule_post(
        cls,
        *,
        post: SocialPost,
        new_scheduled_at: datetime,
        tz_name: Optional[str] = None,
        user=None,
    ) -> SocialPost:
        locked = SocialPost.objects.select_for_update(of=('self',)).get(pk=post.pk)
        if not locked.can_reschedule:
            raise ValidationError(f"Post in status '{locked.status}' cannot be rescheduled.")
        return cls.schedule_post(
            post=locked,
            scheduled_at=new_scheduled_at,
            tz_name=tz_name or locked.timezone,
            user=user,
        )

    @classmethod
    @transaction.atomic
    def cancel_post(cls, *, post: SocialPost, user=None, reason: str = '') -> SocialPost:
        """
        Cancels pending/scheduled targets cleanly.
        If any target is already PUBLISHED externally, preserves its PUBLISHED record and sets
        parent status to PARTIALLY_PUBLISHED instead of falsely marking published content cancelled.
        """
        locked = SocialPost.objects.select_for_update(of=('self',)).get(pk=post.pk)
        if locked.status == SocialPost.Status.PUBLISHED:
            raise ValidationError("Already published posts cannot be cancelled.")
        if locked.status == SocialPost.Status.CANCELLED:
            raise ValidationError("Post is already cancelled.")
        if locked.status == SocialPost.Status.PUBLISHING:
            raise ValidationError("Post is actively dispatching; wait for completion before cancelling.")

        now = timezone.now()
        targets = list(locked.targets.select_for_update(of=('self',)).all())
        already_published = any(t.status == SocialPostTarget.TargetStatus.PUBLISHED for t in targets)

        for target in targets:
            if target.status not in (
                SocialPostTarget.TargetStatus.PUBLISHED,
                SocialPostTarget.TargetStatus.PUBLISHING,
                SocialPostTarget.TargetStatus.CANCELLED,
            ):
                target.status = SocialPostTarget.TargetStatus.CANCELLED
                target.cancelled_at = now
                target.save(update_fields=['status', 'cancelled_at', 'updated_at'])

        locked.cancelled_at = now
        locked.cancelled_by = user
        locked.cancellation_reason = (reason or '').strip()
        locked.updated_by = user
        locked.status = (
            SocialPost.Status.PARTIALLY_PUBLISHED if already_published else SocialPost.Status.CANCELLED
        )
        locked.save(
            update_fields=[
                'status', 'cancelled_at', 'cancelled_by',
                'cancellation_reason', 'updated_by', 'updated_at',
            ]
        )

        SocialPostEvent.objects.create(
            business=locked.business,
            post=locked,
            actor=user,
            event_type=SocialPostEvent.EventType.CANCELLED,
            details={
                'reason': locked.cancellation_reason,
                'already_published_preserved': already_published,
            },
        )
        return locked
