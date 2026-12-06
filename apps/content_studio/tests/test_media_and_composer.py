from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import User
from apps.content_studio.models import SocialMediaFolder, SocialPost, SocialPostTarget
from apps.content_studio.services import ContentApprovalService, ContentComposerService, MediaLibraryService
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    make_business,
    make_fb_connection,
    make_ig_connection,
    make_mp4_upload,
    make_png_upload,
    make_user,
)


class MediaSecurityAndComposerTests(ContentStudioTestCase):
    def setUp(self):
        self.user_a = make_user('owner_a@example.com')
        self.biz_a = make_business('Tenant A', self.user_a)
        self.user_b = make_user('owner_b@example.com')
        self.biz_b = make_business('Tenant B', self.user_b)

        self.fb_a = make_fb_connection(self.biz_a)
        self.ig_a = make_ig_connection(self.biz_a)

    def test_valid_image_and_video_uploads(self):
        img = MediaLibraryService.upload_asset(self.biz_a, make_png_upload(), user=self.user_a, title='Banner')
        self.assertEqual(img.media_type, 'IMAGE')
        self.assertEqual(img.width, 120)
        self.assertEqual(img.height, 80)

        vid = MediaLibraryService.upload_asset(self.biz_a, make_mp4_upload(), user=self.user_a, title='Reel')
        self.assertEqual(vid.media_type, 'VIDEO')

    def test_rejects_svg_html_exe_and_spoofed_mime(self):
        svg = SimpleUploadedFile('xss.svg', b'<svg onload="alert(1)"></svg>', content_type='image/svg+xml')
        with self.assertRaises(ValidationError):
            MediaLibraryService.upload_asset(self.biz_a, svg, user=self.user_a)

        fake_png = SimpleUploadedFile('evil.png', b'<html><script>alert(1)</script></html>', content_type='image/png')
        with self.assertRaises(ValidationError):
            MediaLibraryService.upload_asset(self.biz_a, fake_png, user=self.user_a)

        exe = SimpleUploadedFile('payload.exe', b'MZ\x90\x00\x03\x00', content_type='application/octet-stream')
        with self.assertRaises(ValidationError):
            MediaLibraryService.upload_asset(self.biz_a, exe, user=self.user_a)

    def test_media_serving_is_tenant_isolated_and_cannot_delete_in_use_asset(self):
        asset = MediaLibraryService.upload_asset(self.biz_a, make_png_upload(), user=self.user_a)

        self.client.force_login(self.user_a)
        resp_ok = self.client.get(reverse('content_studio_media_serve', args=[asset.id]))
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok['X-Content-Type-Options'], 'nosniff')
        body = b"".join(resp_ok.streaming_content)
        self.assertGreater(len(body), 0)
        if getattr(resp_ok, 'file_to_stream', None):
            resp_ok.file_to_stream.close()

        self.client.force_login(self.user_b)
        resp_denied = self.client.get(reverse('content_studio_media_serve', args=[asset.id]))
        self.assertEqual(resp_denied.status_code, 404)

        post = ContentComposerService.create_or_update_post(
            business=self.biz_a,
            user=self.user_a,
            title='With Image',
            base_caption='Check this out',
            targets_data=[{
                'channel_connection_id': self.ig_a.id,
                'media_format': SocialPostTarget.MediaFormat.IMAGE,
                'asset_ids': [asset.id],
            }],
        )
        with self.assertRaises(ValidationError):
            MediaLibraryService.delete_unused_asset(asset)
        self.assertIsNotNone(post.id)

    def test_instagram_rejects_text_only_and_long_caption(self):
        asset = MediaLibraryService.upload_asset(self.biz_a, make_png_upload(), user=self.user_a)

        with self.assertRaises(ValidationError):
            ContentComposerService.create_or_update_post(
                business=self.biz_a,
                user=self.user_a,
                title='Invalid IG Text',
                base_caption='No media attached',
                targets_data=[{
                    'channel_connection_id': self.ig_a.id,
                    'media_format': SocialPostTarget.MediaFormat.TEXT,
                    'asset_ids': [],
                }],
            )

        with self.assertRaises(ValidationError):
            ContentComposerService.create_or_update_post(
                business=self.biz_a,
                user=self.user_a,
                title='Too Long IG',
                base_caption='A' * 2205,
                targets_data=[{
                    'channel_connection_id': self.ig_a.id,
                    'media_format': SocialPostTarget.MediaFormat.IMAGE,
                    'asset_ids': [asset.id],
                }],
            )

    def test_edit_increments_version_and_invalidates_approval(self):
        reviewer = make_user('reviewer@example.com', role=User.Role.TEAM_MEMBER)
        post = ContentComposerService.create_or_update_post(
            business=self.biz_a,
            user=self.user_a,
            title='Promo',
            base_caption='Initial caption',
            targets_data=[{
                'channel_connection_id': self.fb_a.id,
                'media_format': SocialPostTarget.MediaFormat.TEXT,
            }],
        )
        ContentApprovalService.submit_for_approval(post, self.user_a)
        ContentApprovalService.approve_post(post, reviewer, comments='Looks good')
        post.refresh_from_db()
        self.assertEqual(post.approval_status, SocialPost.ApprovalStatus.APPROVED)

        updated = ContentComposerService.create_or_update_post(
            business=self.biz_a,
            user=self.user_a,
            title='Promo',
            base_caption='Edited caption after approval',
            targets_data=[{
                'channel_connection_id': self.fb_a.id,
                'media_format': SocialPostTarget.MediaFormat.TEXT,
            }],
            post=post,
        )
        self.assertEqual(updated.content_version, 2)
        self.assertEqual(updated.approval_status, SocialPost.ApprovalStatus.PENDING)
        self.assertEqual(updated.status, SocialPost.Status.DRAFT)
