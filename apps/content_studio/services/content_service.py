"""
Content Composer Service for SocialPost & SocialPostTarget authoring,
platform-specific validation, preview construction, and strict approval invalidation.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialContentCategory,
    SocialContentTemplate,
    SocialMediaAsset,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostTarget,
)
from apps.content_studio.services.account_service import SocialAccountCapabilityService
from apps.content_studio.services.media_service import MediaLibraryService
from apps.integrations.models import ChannelConnection

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES = [
    ('Product Promotion', '#4f46e5'),
    ('Educational', '#0ea5e9'),
    ('Company Updates', '#10b981'),
    ('Events', '#f59e0b'),
    ('Offers', '#ef4444'),
    ('Customer Stories', '#8b5cf6'),
    ('Announcements', '#ec4899'),
    ('Behind the Scenes', '#6366f1'),
    ('Testimonials', '#14b8a6'),
]

FACEBOOK_MAX_CAPTION_LEN = 63206
INSTAGRAM_MAX_CAPTION_LEN = 2200
INSTAGRAM_MAX_HASHTAGS = 30


class ContentComposerService:
    """Handles post drafting, multi-platform target configuration, validation, and duplication."""

    @classmethod
    def seed_default_categories(cls, business) -> None:
        for name, color in DEFAULT_CATEGORIES:
            SocialContentCategory.objects.get_or_create(
                business=business,
                name=name,
                defaults={'color': color},
            )

    @classmethod
    def validate_platform_content(
        cls,
        platform: str,
        caption: str,
        hashtags: List[str],
        media_format: str,
        assets: List[SocialMediaAsset],
        link_url: str = '',
    ) -> None:
        rendered = caption or ''
        if hashtags:
            rendered = f"{rendered}\n\n" + " ".join(f"#{h.lstrip('#')}" for h in hashtags if str(h).strip())

        if platform == SocialPostTarget.Platform.FACEBOOK:
            if len(rendered) > FACEBOOK_MAX_CAPTION_LEN:
                raise ValidationError(f"Facebook caption exceeds {FACEBOOK_MAX_CAPTION_LEN} characters.")
            if media_format == SocialPostTarget.MediaFormat.TEXT and not rendered.strip() and not link_url:
                raise ValidationError("Facebook text post cannot be empty.")
            if media_format == SocialPostTarget.MediaFormat.LINK and not link_url:
                raise ValidationError("Link URL is required for a Facebook Link post.")

        elif platform == SocialPostTarget.Platform.INSTAGRAM:
            if len(rendered) > INSTAGRAM_MAX_CAPTION_LEN:
                raise ValidationError(f"Instagram caption exceeds {INSTAGRAM_MAX_CAPTION_LEN} characters ({len(rendered)}).")
            if len([h for h in (hashtags or []) if str(h).strip()]) > INSTAGRAM_MAX_HASHTAGS:
                raise ValidationError(f"Instagram allows at most {INSTAGRAM_MAX_HASHTAGS} hashtags per post.")
            if media_format in (SocialPostTarget.MediaFormat.TEXT, SocialPostTarget.MediaFormat.LINK):
                raise ValidationError("Instagram does not support text-only or standalone link posts; attach media.")

        ok, msg = MediaLibraryService.validate_assets_for_platform(platform, media_format, assets)
        if not ok:
            raise ValidationError(msg)

    @staticmethod
    def _build_publishable_snapshot(post: SocialPost) -> Dict[str, Any]:
        targets_sig = []
        for t in post.targets.prefetch_related('media_assets').order_by('channel_connection_id'):
            targets_sig.append({
                'conn_id': t.channel_connection_id,
                'platform': t.platform,
                'media_format': t.media_format,
                'caption': t.caption or '',
                'hashtags': list(t.hashtags or []),
                'link_url': t.link_url or '',
                'first_comment': t.first_comment or '',
                'asset_ids': sorted(t.media_assets.values_list('id', flat=True)),
            })
        return {
            'version': post.content_version,
            'title': post.title,
            'base_caption': post.base_caption or '',
            'base_hashtags': list(post.base_hashtags or []),
            'link_url': post.link_url or '',
            'first_comment': post.first_comment or '',
            'targets': targets_sig,
        }

    @classmethod
    @transaction.atomic
    def create_or_update_post(
        cls,
        *,
        business,
        user,
        title: str,
        base_caption: str,
        base_hashtags: Optional[List[str]] = None,
        category: Optional[SocialContentCategory] = None,
        template: Optional[SocialContentTemplate] = None,
        link_url: str = '',
        first_comment: str = '',
        internal_description: str = '',
        timezone_name: str = 'UTC',
        ai_generated: bool = False,
        targets_data: Optional[List[Dict[str, Any]]] = None,
        post: Optional[SocialPost] = None,
    ) -> SocialPost:
        """
        Creates or updates a SocialPost and its per-account SocialPostTargets atomically.
        Enforces tenant ownership, platform validation, and full approval invalidation whenever
        caption, hashtags, links, first comment, target accounts, media assets, or formats change.
        """
        studio_settings = ContentStudioSettings.for_business(business)
        clean_hashtags = [h.strip().lstrip('#') for h in (base_hashtags or []) if str(h).strip()]

        is_edit = post is not None
        prev_snapshot: Optional[Dict[str, Any]] = None
        was_approved = False

        if is_edit:
            post = SocialPost.objects.select_for_update(of=('self',)).get(pk=post.pk, business=business)
            if not post.is_editable:
                raise ValidationError(f"Post in '{post.status}' state cannot be edited.")

            prev_snapshot = cls._build_publishable_snapshot(post)
            was_approved = post.approval_status == SocialPost.ApprovalStatus.APPROVED

            post.title = title.strip()[:255]
            post.internal_description = internal_description
            post.category = category
            post.template = template
            post.base_caption = base_caption
            post.base_hashtags = clean_hashtags
            post.link_url = link_url
            post.first_comment = first_comment
            post.timezone = timezone_name or studio_settings.default_timezone
            post.updated_by = user
            post.save()
        else:
            requires_app = studio_settings.require_approval or ai_generated
            post = SocialPost.objects.create(
                business=business,
                title=title.strip()[:255],
                internal_description=internal_description,
                category=category,
                template=template,
                base_caption=base_caption,
                base_hashtags=clean_hashtags,
                link_url=link_url,
                first_comment=first_comment,
                status=SocialPost.Status.DRAFT,
                approval_status=(
                    SocialPost.ApprovalStatus.PENDING if requires_app else SocialPost.ApprovalStatus.NOT_REQUIRED
                ),
                requires_approval=requires_app,
                ai_generated=ai_generated,
                timezone=timezone_name or studio_settings.default_timezone,
                created_by=user,
                updated_by=user,
            )

        # Configure targets
        if targets_data is not None:
            keep_conn_ids = set()
            for tdata in targets_data:
                conn_id = tdata.get('channel_connection_id')
                conn = ChannelConnection.objects.filter(pk=conn_id, business=business).first()
                if not conn:
                    raise ValidationError(f"Channel connection #{conn_id} not found for this business.")
                keep_conn_ids.add(conn.id)

                cap = SocialAccountCapabilityService.evaluate_connection(conn)
                if not cap.can_publish and cap.health_status != 'PUBLISHING_SUSPENDED':
                    raise ValidationError(f"{conn.display_name}: {cap.reason}")

                t_caption = tdata.get('caption') if tdata.get('caption') is not None else ''
                t_hashtags = tdata.get('hashtags') if tdata.get('hashtags') is not None else []
                t_hashtags = [h.strip().lstrip('#') for h in t_hashtags if str(h).strip()]
                t_link = tdata.get('link_url', '') or link_url
                t_first_comment = tdata.get('first_comment', '') or first_comment
                asset_ids = [int(aid) for aid in (tdata.get('asset_ids') or []) if str(aid).isdigit()]
                assets = list(SocialMediaAsset.objects.filter(business=business, id__in=asset_ids, is_archived=False))
                if len(assets) != len(set(asset_ids)):
                    raise ValidationError("One or more selected media assets do not belong to this business.")

                media_format = tdata.get('media_format') or cls._infer_media_format(conn.channel_type, assets, t_link)
                eff_caption = t_caption if t_caption else base_caption
                eff_tags = t_hashtags if t_hashtags else clean_hashtags

                cls.validate_platform_content(
                    platform=conn.channel_type,
                    caption=eff_caption,
                    hashtags=eff_tags,
                    media_format=media_format,
                    assets=assets,
                    link_url=t_link,
                )

                existing_target = SocialPostTarget.objects.filter(post=post, channel_connection=conn).first()
                if existing_target and existing_target.status == SocialPostTarget.TargetStatus.PUBLISHED:
                    continue

                if existing_target:
                    target = existing_target
                    target.platform = conn.channel_type
                    target.media_format = media_format
                    target.caption = t_caption
                    target.hashtags = t_hashtags
                    target.link_url = t_link
                    target.first_comment = t_first_comment
                    target.media_config = {'asset_ids': asset_ids}
                    target.save()
                else:
                    target = SocialPostTarget.objects.create(
                        business=business,
                        post=post,
                        channel_connection=conn,
                        platform=conn.channel_type,
                        media_format=media_format,
                        caption=t_caption,
                        hashtags=t_hashtags,
                        link_url=t_link,
                        first_comment=t_first_comment,
                        media_config={'asset_ids': asset_ids},
                        status=SocialPostTarget.TargetStatus.DRAFT,
                        idempotency_key=f"cs:post:{post.id}:conn:{conn.id}"[:140],
                    )
                target.media_assets.set(assets)

            # Remove deselected draft targets (never remove already published targets)
            post.targets.exclude(channel_connection_id__in=keep_conn_ids).filter(
                status__in=[
                    SocialPostTarget.TargetStatus.DRAFT,
                    SocialPostTarget.TargetStatus.PENDING_APPROVAL,
                    SocialPostTarget.TargetStatus.APPROVED,
                    SocialPostTarget.TargetStatus.SCHEDULED,
                ]
            ).delete()

        # Detect ANY publishable change (caption, media, destinations, format, hashtags, link, first comment)
        if is_edit and prev_snapshot is not None:
            new_snapshot = cls._build_publishable_snapshot(post)
            comparable_prev = {k: v for k, v in prev_snapshot.items() if k != 'version'}
            comparable_new = {k: v for k, v in new_snapshot.items() if k != 'version'}
            if comparable_prev != comparable_new:
                post.content_version += 1
                update_fields = ['content_version', 'updated_at']
                if was_approved and (post.requires_approval or studio_settings.require_approval):
                    post.approval_status = SocialPost.ApprovalStatus.PENDING
                    post.status = SocialPost.Status.DRAFT
                    update_fields.extend(['approval_status', 'status'])
                    post.targets.filter(
                        status__in=[
                            SocialPostTarget.TargetStatus.APPROVED,
                            SocialPostTarget.TargetStatus.SCHEDULED,
                            SocialPostTarget.TargetStatus.PENDING_APPROVAL,
                        ]
                    ).update(status=SocialPostTarget.TargetStatus.DRAFT, scheduled_at=None)
                    new_snapshot['version'] = post.content_version
                    SocialPostApproval.objects.create(
                        business=business,
                        post=post,
                        action=SocialPostApproval.Action.APPROVAL_INVALIDATED,
                        actor=user,
                        comments="Publishable content, media, format, or destinations changed after approval; re-approval required.",
                        content_version_reviewed=post.content_version,
                        previous_snapshot=prev_snapshot,
                        current_snapshot=new_snapshot,
                    )
                post.save(update_fields=update_fields)

        SocialPostEvent.objects.create(
            business=business,
            post=post,
            actor=user,
            event_type=SocialPostEvent.EventType.EDITED if is_edit else SocialPostEvent.EventType.CREATED,
            details={'title': post.title, 'content_version': post.content_version},
        )
        return post

    @classmethod
    def _infer_media_format(cls, platform: str, assets: List[SocialMediaAsset], link_url: str = '') -> str:
        if not assets:
            if platform == SocialPostTarget.Platform.FACEBOOK and link_url:
                return SocialPostTarget.MediaFormat.LINK
            return SocialPostTarget.MediaFormat.TEXT
        if len(assets) > 1:
            return SocialPostTarget.MediaFormat.CAROUSEL
        if assets[0].media_type == SocialMediaAsset.MediaType.VIDEO:
            return (
                SocialPostTarget.MediaFormat.REEL
                if platform == SocialPostTarget.Platform.INSTAGRAM
                else SocialPostTarget.MediaFormat.VIDEO
            )
        return SocialPostTarget.MediaFormat.IMAGE

    @classmethod
    @transaction.atomic
    def duplicate_post(cls, original: SocialPost, user) -> SocialPost:
        studio_settings = ContentStudioSettings.for_business(original.business)
        requires_app = studio_settings.require_approval or original.ai_generated
        cloned = SocialPost.objects.create(
            business=original.business,
            title=f"Copy of {original.title}"[:255],
            internal_description=original.internal_description,
            category=original.category,
            template=original.template,
            base_caption=original.base_caption,
            base_hashtags=list(original.base_hashtags or []),
            link_url=original.link_url,
            first_comment=original.first_comment,
            status=SocialPost.Status.DRAFT,
            approval_status=(
                SocialPost.ApprovalStatus.PENDING if requires_app else SocialPost.ApprovalStatus.NOT_REQUIRED
            ),
            requires_approval=requires_app,
            ai_generated=original.ai_generated,
            timezone=original.timezone,
            created_by=user,
            updated_by=user,
        )
        for t in original.targets.all():
            new_t = SocialPostTarget.objects.create(
                business=original.business,
                post=cloned,
                channel_connection=t.channel_connection,
                platform=t.platform,
                media_format=t.media_format,
                caption=t.caption,
                hashtags=list(t.hashtags or []),
                link_url=t.link_url,
                first_comment=t.first_comment,
                media_config=dict(t.media_config or {}),
                status=SocialPostTarget.TargetStatus.DRAFT,
                idempotency_key=f"cs:post:{cloned.id}:conn:{t.channel_connection_id}"[:140],
            )
            new_t.media_assets.set(t.media_assets.all())

        SocialPostEvent.objects.create(
            business=original.business,
            post=cloned,
            actor=user,
            event_type=SocialPostEvent.EventType.DUPLICATED,
            details={'source_post_id': original.id},
        )
        return cloned

    @classmethod
    def build_preview_payload(cls, post: SocialPost) -> List[Dict[str, Any]]:
        previews = []
        for target in post.targets.select_related('channel_connection').prefetch_related('media_assets'):
            meta = target.channel_connection.metadata or {}
            previews.append({
                'target_id': target.id,
                'platform': target.platform,
                'account_name': target.channel_connection.display_name,
                'account_avatar': meta.get('picture_url') or meta.get('profile_picture_url') or '',
                'media_format': target.media_format,
                'rendered_text': target.rendered_text(),
                'link_url': target.link_url or post.link_url,
                'assets': list(target.media_assets.all()),
                'disclaimer': 'Illustrative preview only. Final rendering depends on platform processing.',
            })
        return previews
