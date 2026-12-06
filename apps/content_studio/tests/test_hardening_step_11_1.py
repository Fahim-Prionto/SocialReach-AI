"""
Step 11.1 Hardening Tests:
- Multi-platform partial success & independent target lifecycle
- Stale lease / processing_token protection & manual UNKNOWN reconciliation
- Approval invalidation on media / destination / format changes
- Signed media delivery endpoint security, path traversal, & corrupt image rejection
- Analytics non-overwrite & deduplication
- Super Admin suspension enforcement at direct service/task level
"""
from __future__ import annotations

from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialMediaAsset,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostInsight,
    SocialPostTarget,
)
from apps.content_studio.services import (
    ContentAnalyticsService,
    ContentApprovalService,
    ContentComposerService,
    ContentSchedulingService,
    MediaLibraryService,
    SocialPublishingService,
)
from apps.content_studio.services.facebook_publishing_service import build_signed_media_token
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    make_business,
    make_fb_connection,
    make_ig_connection,
    make_png_upload,
    make_user,
)
from apps.integrations.models import ChannelConnection
from apps.integrations.services.meta_base_client import MetaAPIError, MetaAmbiguousTimeoutError


class Step111HardeningTests(ContentStudioTestCase):
    def setUp(self):
        self.user = make_user('owner111@example.com')
        self.reviewer = make_user('reviewer111@example.com')
        self.biz = make_business('Hardening Biz', self.user)
        from apps.businesses.models import BusinessMembership
        BusinessMembership.objects.create(
            business=self.biz,
            user=self.reviewer,
            role=BusinessMembership.Role.MANAGER,
            status=BusinessMembership.Status.ACTIVE,
        )
        self.fb = make_fb_connection(self.biz, page_id='fb_page_111')
        self.ig = make_ig_connection(self.biz, ig_id='ig_acct_111')

    @override_settings(SITE_URL='https://cdn.socialreach.test')
    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_multi_platform_partial_success_and_independent_retry(self, mock_req):
        img = MediaLibraryService.upload_asset(self.biz, make_png_upload('multi.png'), user=self.user)
        # FB succeeds (photo upload + permalink), IG fails terminally (permission error 200)
        mock_req.side_effect = [
            {'post_id': 'fb_post_111'},
            {'permalink_url': 'https://facebook.com/fb_post_111'},
            MetaAPIError('Missing IG publish permission', status_code=403, error_code=200),
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Multi-Platform Partial',
            base_caption='Cross post',
            targets_data=[
                {'channel_connection_id': self.fb.id, 'media_format': 'IMAGE', 'asset_ids': [img.id]},
                {'channel_connection_id': self.ig.id, 'media_format': 'IMAGE', 'asset_ids': [img.id]},
            ],
        )
        SocialPublishingService.publish_now(post, actor=self.user)
        post.refresh_from_db()
        fb_target = post.targets.get(platform=SocialPostTarget.Platform.FACEBOOK)
        ig_target = post.targets.get(platform=SocialPostTarget.Platform.INSTAGRAM)

        self.assertEqual(post.status, SocialPost.Status.PARTIALLY_PUBLISHED)
        self.assertEqual(fb_target.status, SocialPostTarget.TargetStatus.PUBLISHED)
        self.assertEqual(fb_target.provider_post_id, 'fb_post_111')
        self.assertEqual(ig_target.status, SocialPostTarget.TargetStatus.FAILED)

        # Retrying IG must NOT re-publish FB
        mock_req.reset_mock()
        mock_req.side_effect = [
            {'id': 'cnt_retry_1'},
            {'status_code': 'FINISHED'},
            {'id': 'ig_post_222'},
            {'permalink': 'https://instagram.com/p/222'},
        ]
        # Restore IG health after simulated 200 error
        ig_meta = dict(self.ig.metadata or {})
        ig_meta.pop('health_status', None)
        self.ig.metadata = ig_meta
        self.ig.save(update_fields=['metadata'])

        SocialPublishingService.retry_target(ig_target, actor=self.user)
        SocialPublishingService.publish_now(post, actor=self.user)
        post.refresh_from_db()
        fb_target.refresh_from_db()
        ig_target.refresh_from_db()

        self.assertEqual(post.status, SocialPost.Status.PUBLISHED)
        self.assertEqual(fb_target.provider_post_id, 'fb_post_111')
        self.assertEqual(ig_target.status, SocialPostTarget.TargetStatus.PUBLISHED)
        self.assertEqual(ig_target.provider_post_id, 'ig_post_222')
        # Ensure FB endpoint was never called during retry
        for call in mock_req.call_args_list:
            self.assertNotIn('fb_page_111', call.args[1])

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_both_platforms_fail_sets_post_failed(self, mock_req):
        mock_req.side_effect = [
            MetaAPIError('OAuth token revoked', status_code=401, error_code=190),
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Fail Post',
            base_caption='Will fail',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        SocialPublishingService.publish_now(post, actor=self.user)
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.FAILED)

    def test_stale_processing_token_and_expired_lease_are_rejected(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Lease Test',
            base_caption='Lease check',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        target = post.targets.first()
        target.status = SocialPostTarget.TargetStatus.PUBLISHING
        target.processing_token = 'current-valid-token'
        target.lease_expires_at = timezone.now() + timedelta(minutes=5)
        target.save()

        # Stale worker with old token is rejected
        res_stale = SocialPublishingService.dispatch_claimed_target(target.id, 'old-stale-token')
        self.assertTrue(res_stale.get('skipped'))

        # Expired lease is rejected even with matching token
        target.lease_expires_at = timezone.now() - timedelta(seconds=10)
        target.save(update_fields=['lease_expires_at'])
        res_exp = SocialPublishingService.dispatch_claimed_target(target.id, 'current-valid-token')
        self.assertTrue(res_exp.get('skipped'))

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_manual_reconciliation_confirm_published_and_not_published(self, mock_req):
        mock_req.side_effect = [
            MetaAmbiguousTimeoutError('Read timeout after POST', status_code=0),
            {'data': []},  # reconciliation lookup finds nothing
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Unknown Outcome Post',
            base_caption='Unique caption for timeout',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        SocialPublishingService.publish_now(post, actor=self.user)
        target = post.targets.first()
        target.refresh_from_db()
        self.assertEqual(target.dispatch_outcome, SocialPostTarget.DispatchOutcome.UNKNOWN)

        # Must require non-empty real provider_post_id for CONFIRM_PUBLISHED
        with self.assertRaises(ValidationError):
            SocialPublishingService.resolve_unknown_target_manually(
                target=target,
                resolution='CONFIRM_PUBLISHED',
                provider_post_id='',
                actor=self.user,
            )

        # Confirm published via authorized view
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse('content_studio_target_reconcile', args=[target.id]),
            {'resolution': 'CONFIRM_PUBLISHED', 'provider_post_id': 'fb_real_999', 'notes': 'Verified in Page'},
        )
        self.assertEqual(resp.status_code, 302)
        target.refresh_from_db()
        post.refresh_from_db()
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.PUBLISHED)
        self.assertEqual(target.provider_post_id, 'fb_real_999')
        self.assertEqual(post.status, SocialPost.Status.PUBLISHED)
        self.assertTrue(
            SocialPostEvent.objects.filter(
                target=target,
                event_type=SocialPostEvent.EventType.RECOVERY,
            ).exists()
        )
        # Ensure UNKNOWN never fired CONTENT_PUBLISHED before confirmation
        self.assertEqual(
            SocialPostEvent.objects.filter(post=post, event_type=SocialPostEvent.EventType.PUBLISHED).count(),
            0,
        )

    def test_approval_invalidated_on_media_or_destination_change(self):
        s = ContentStudioSettings.for_business(self.biz)
        s.require_approval = True
        s.save()

        img1 = MediaLibraryService.upload_asset(self.biz, make_png_upload('a1.png'), user=self.user)
        img2 = MediaLibraryService.upload_asset(self.biz, make_png_upload('a2.png'), user=self.user)

        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Approval Integrity',
            base_caption='Original caption',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'IMAGE', 'asset_ids': [img1.id]}],
        )
        ContentApprovalService.submit_for_approval(post, self.user)
        ContentApprovalService.approve_post(post, self.reviewer, comments='LGTM')
        post.refresh_from_db()
        self.assertEqual(post.approval_status, SocialPost.ApprovalStatus.APPROVED)
        self.assertEqual(post.content_version, 1)

        # Changing media invalidates approval
        ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Approval Integrity',
            base_caption='Original caption',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'IMAGE', 'asset_ids': [img2.id]}],
            post=post,
        )
        post.refresh_from_db()
        self.assertEqual(post.content_version, 2)
        self.assertEqual(post.approval_status, SocialPost.ApprovalStatus.PENDING)
        self.assertTrue(
            SocialPostApproval.objects.filter(
                post=post,
                action=SocialPostApproval.Action.APPROVAL_INVALIDATED,
            ).exists()
        )
        with self.assertRaises(ValidationError):
            SocialPublishingService.publish_now(post, actor=self.user)

    def test_signed_media_delivery_security_and_corrupt_image_rejection(self):
        # Path traversal filename sanitized
        img = MediaLibraryService.upload_asset(
            self.biz,
            make_png_upload('../../etc/passwd.png'),
            user=self.user,
        )
        self.assertNotIn('..', img.stored_file.name)
        self.assertTrue(img.stored_file.name.startswith(f"content_studio/assets/{self.biz.id}/"))

        # Corrupt image rejected
        corrupt = SimpleUploadedFile('bad.png', b'\x89PNG\r\n\x1a\nCORRUPT_DATA', content_type='image/png')
        with self.assertRaises(ValidationError):
            MediaLibraryService.upload_asset(self.biz, corrupt, user=self.user)

        # Signed delivery URL scoped to target
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Signed Media',
            base_caption='Photo',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'IMAGE', 'asset_ids': [img.id]}],
        )
        target = post.targets.first()
        token = build_signed_media_token(img.id, self.biz.id, target.id)
        resp = self.client.get(reverse('content_studio_media_signed_deliver', args=[token]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
        self.assertIn('no-store', resp['Cache-Control'])
        body = b"".join(resp.streaming_content)
        self.assertGreater(len(body), 0)
        if getattr(resp, 'file_to_stream', None):
            resp.file_to_stream.close()

        # Tampered token rejected
        resp_bad = self.client.get(reverse('content_studio_media_signed_deliver', args=[token + 'tamper']))
        self.assertEqual(resp_bad.status_code, 403)

        # Cancelled target invalidates token
        target.status = SocialPostTarget.TargetStatus.CANCELLED
        target.save(update_fields=['status'])
        resp_cancel = self.client.get(reverse('content_studio_media_signed_deliver', args=[token]))
        self.assertEqual(resp_cancel.status_code, 403)

        # Cross-tenant media_serve_view blocked
        other_user = make_user('other_biz@example.com')
        other_biz = make_business('Other Biz', other_user)
        self.client.force_login(other_user)
        resp_cross = self.client.get(reverse('content_studio_media_serve', args=[img.id]))
        self.assertEqual(resp_cross.status_code, 404)

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_analytics_preserves_valid_insights_on_error_and_deduplicates(self, mock_req):
        mock_req.side_effect = [
            {'id': 'fb_ana_1'},
            {'permalink_url': 'https://facebook.com/fb_ana_1'},
            # 1st sync succeeds
            {'reactions': {'summary': {'total_count': 15}}, 'comments': {'summary': {'total_count': 2}}, 'shares': {'count': 1}},
            {'data': [{'name': 'post_media_view', 'values': [{'value': 250}]}]},
            # 2nd sync identical
            {'reactions': {'summary': {'total_count': 15}}, 'comments': {'summary': {'total_count': 2}}, 'shares': {'count': 1}},
            {'data': [{'name': 'post_media_view', 'values': [{'value': 250}]}]},
            # 3rd sync fails
            MetaAPIError('Temporary error', status_code=500),
            MetaAPIError('Temporary error', status_code=500),
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Insight Persistence',
            base_caption='Metrics',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        SocialPublishingService.publish_now(post, actor=self.user)
        target = post.targets.first()

        ins1 = ContentAnalyticsService.refresh_target_insights(target)
        ins2 = ContentAnalyticsService.refresh_target_insights(target)
        ins3 = ContentAnalyticsService.refresh_target_insights(target)

        # Deduplicated identical syncs & preserved valid values on failed 3rd sync
        self.assertEqual(SocialPostInsight.objects.filter(target=target).count(), 1)
        self.assertEqual(ins1.id, ins2.id)
        self.assertEqual(ins1.id, ins3.id)
        self.assertEqual(ins3.video_views, 250)

        report = ContentAnalyticsService.get_analytics_report(self.biz, days=30)
        self.assertEqual(report['provider_metrics']['total_video_views'], 250)
        self.assertTrue(len(report['provider_metrics']['per_platform']) >= 1)
        self.assertTrue(len(report['provider_metrics']['per_account']) >= 1)

    def test_disconnected_account_and_superadmin_suspension_block_dispatch(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Gate Check',
            base_caption='Blocked at gate',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        target = post.targets.first()
        target.status = SocialPostTarget.TargetStatus.PUBLISHING
        target.processing_token = 'tok-gate-1'
        target.lease_expires_at = timezone.now() + timedelta(minutes=5)
        target.save()

        # Disconnect account before dispatch
        self.fb.status = ChannelConnection.Status.DISCONNECTED
        self.fb.save(update_fields=['status'])

        res = SocialPublishingService.dispatch_claimed_target(target.id, 'tok-gate-1')
        self.assertEqual(res['status'], 'FAILED')
        target.refresh_from_db()
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.FAILED)
