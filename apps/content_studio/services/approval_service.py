"""Content Studio Approval Workflow Service with separation-of-duties & audit trail."""
from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostTarget,
)


class ContentApprovalService:
    """Manages submission, approval, rejection, and change-request transitions."""

    @classmethod
    @transaction.atomic
    def submit_for_approval(cls, post: SocialPost, user) -> SocialPost:
        post = SocialPost.objects.select_for_update().get(pk=post.pk)
        if post.status not in (
            SocialPost.Status.DRAFT,
            SocialPost.Status.CHANGES_REQUESTED,
            SocialPost.Status.REJECTED,
        ):
            raise ValidationError(f"Post in '{post.status}' state cannot be submitted for approval.")

        if not post.targets.exists():
            raise ValidationError("Select at least one connected social account before submitting for approval.")

        post.status = SocialPost.Status.PENDING_APPROVAL
        post.approval_status = SocialPost.ApprovalStatus.PENDING
        post.requires_approval = True
        post.save(update_fields=['status', 'approval_status', 'requires_approval', 'updated_at'])

        post.targets.filter(
            status__in=[SocialPostTarget.TargetStatus.DRAFT]
        ).update(status=SocialPostTarget.TargetStatus.PENDING_APPROVAL)

        SocialPostApproval.objects.create(
            business=post.business,
            post=post,
            action=SocialPostApproval.Action.SUBMITTED,
            actor=user,
            content_version_reviewed=post.content_version,
            current_snapshot={'title': post.title, 'caption': post.base_caption, 'version': post.content_version},
        )
        SocialPostEvent.objects.create(
            business=post.business,
            post=post,
            actor=user,
            event_type=SocialPostEvent.EventType.SUBMITTED_FOR_APPROVAL,
            details={'version': post.content_version},
        )
        return post

    @classmethod
    @transaction.atomic
    def approve_post(cls, post: SocialPost, approver, comments: str = '') -> SocialPost:
        post = SocialPost.objects.select_for_update().get(pk=post.pk)
        if post.status != SocialPost.Status.PENDING_APPROVAL:
            raise ValidationError(f"Post #{post.id} is not pending approval (status={post.status}).")

        studio_settings, _ = ContentStudioSettings.objects.get_or_create(business=post.business)
        if (
            studio_settings.require_separation_of_duties
            and post.created_by_id == approver.id
            and not getattr(approver, 'is_superuser', False)
        ):
            raise PermissionDenied(
                "Separation of duties is enabled: content creators cannot approve their own posts."
            )

        post.status = SocialPost.Status.APPROVED
        post.approval_status = SocialPost.ApprovalStatus.APPROVED
        post.save(update_fields=['status', 'approval_status', 'updated_at'])

        post.targets.filter(
            status=SocialPostTarget.TargetStatus.PENDING_APPROVAL
        ).update(status=SocialPostTarget.TargetStatus.APPROVED)

        SocialPostApproval.objects.create(
            business=post.business,
            post=post,
            action=SocialPostApproval.Action.APPROVED,
            actor=approver,
            comments=comments,
            content_version_reviewed=post.content_version,
            current_snapshot={'version': post.content_version},
        )
        SocialPostEvent.objects.create(
            business=post.business,
            post=post,
            actor=approver,
            event_type=SocialPostEvent.EventType.APPROVED,
            details={'comments': comments, 'version': post.content_version},
        )
        return post

    @classmethod
    @transaction.atomic
    def reject_post(cls, post: SocialPost, approver, reason: str = '') -> SocialPost:
        post = SocialPost.objects.select_for_update().get(pk=post.pk)
        if post.status != SocialPost.Status.PENDING_APPROVAL:
            raise ValidationError(f"Post #{post.id} is not pending approval.")
        if not (reason or '').strip():
            raise ValidationError("A rejection reason is required.")

        post.status = SocialPost.Status.REJECTED
        post.approval_status = SocialPost.ApprovalStatus.REJECTED
        post.save(update_fields=['status', 'approval_status', 'updated_at'])

        post.targets.filter(
            status=SocialPostTarget.TargetStatus.PENDING_APPROVAL
        ).update(status=SocialPostTarget.TargetStatus.DRAFT)

        SocialPostApproval.objects.create(
            business=post.business,
            post=post,
            action=SocialPostApproval.Action.REJECTED,
            actor=approver,
            comments=reason,
            content_version_reviewed=post.content_version,
        )
        SocialPostEvent.objects.create(
            business=post.business,
            post=post,
            actor=approver,
            event_type=SocialPostEvent.EventType.REJECTED,
            details={'reason': reason},
        )
        return post

    @classmethod
    @transaction.atomic
    def request_changes(cls, post: SocialPost, approver, comments: str = '') -> SocialPost:
        post = SocialPost.objects.select_for_update().get(pk=post.pk)
        if post.status != SocialPost.Status.PENDING_APPROVAL:
            raise ValidationError(f"Post #{post.id} is not pending approval.")
        if not (comments or '').strip():
            raise ValidationError("Please specify the requested changes.")

        post.status = SocialPost.Status.CHANGES_REQUESTED
        post.approval_status = SocialPost.ApprovalStatus.CHANGES_REQUESTED
        post.save(update_fields=['status', 'approval_status', 'updated_at'])

        post.targets.filter(
            status=SocialPostTarget.TargetStatus.PENDING_APPROVAL
        ).update(status=SocialPostTarget.TargetStatus.DRAFT)

        SocialPostApproval.objects.create(
            business=post.business,
            post=post,
            action=SocialPostApproval.Action.CHANGES_REQUESTED,
            actor=approver,
            comments=comments,
            content_version_reviewed=post.content_version,
        )
        SocialPostEvent.objects.create(
            business=post.business,
            post=post,
            actor=approver,
            event_type=SocialPostEvent.EventType.CHANGES_REQUESTED,
            details={'comments': comments},
        )
        return post
