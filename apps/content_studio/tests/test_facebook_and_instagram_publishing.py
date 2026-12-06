from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.content_studio.models import SocialPostTarget
from apps.content_studio.services import (
    ContentComposerService,
    FacebookPublishingService,
    InstagramPublishingService,
    MediaLibraryService,
    SocialPublishingService,
)
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    make_business,
    make_fb_connection,
    make_ig_connection,
    make_mp4_upload,
    make_png_upload,
    make_user,
)


class FacebookAndInstagramPublishingTests(ContentStudioTestCase):
    def setUp(self):
        self.user = make_user('pub@example.com')
        self.biz = make_business('Publisher Biz', self.user)
        self.fb = make_fb_connection(self.biz, page_id='page_99')
        self.ig = make_ig_connection(self.biz, ig_id='ig_88')

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_facebook_text_link_and_first_comment(self, mock_req):
        mock_req.side_effect = [
            {'id': 'page_99_1001'},
            {'permalink_url': 'https://facebook.com/page_99/posts/1001'},
            {'id': 'comment_1'},
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='FB Link',
            base_caption='Read our update',
            base_hashtags=['update'],
            link_url='https://example.com/news',
            first_comment='Drop questions below!',
            targets_data=[{
                'channel_connection_id': self.fb.id,
                'media_format': SocialPostTarget.MediaFormat.LINK,
            }],
        )
        results = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'PUBLISHED')
        self.assertEqual(results[0]['provider_post_id'], 'page_99_1001')

        first_call = mock_req.call_args_list[0]
        self.assertEqual(first_call.args[0], 'POST')
        self.assertEqual(first_call.args[1], 'page_99/feed')
        self.assertFalse(first_call.kwargs.get('retry_on_timeout', True))

    @override_settings(SITE_URL='https://cdn.socialreach.test')
    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_facebook_carousel_publishes_unpublished_photos_and_attached_media(self, mock_req):
        img1 = MediaLibraryService.upload_asset(self.biz, make_png_upload('1.png'), user=self.user)
        img2 = MediaLibraryService.upload_asset(self.biz, make_png_upload('2.png'), user=self.user)
        mock_req.side_effect = [
            {'id': 'photo_1'},
            {'id': 'photo_2'},
            {'id': 'page_99_carousel_55'},
            {'permalink_url': 'https://facebook.com/page_99/posts/55'},
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='FB Carousel',
            base_caption='Swipe through!',
            targets_data=[{
                'channel_connection_id': self.fb.id,
                'media_format': SocialPostTarget.MediaFormat.CAROUSEL,
                'asset_ids': [img1.id, img2.id],
            }],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'PUBLISHED')
        feed_call = mock_req.call_args_list[2]
        self.assertEqual(feed_call.args[1], 'page_99/feed')
        self.assertEqual(
            feed_call.kwargs['json_data']['attached_media'],
            [{'media_fbid': 'photo_1'}, {'media_fbid': 'photo_2'}],
        )

    @override_settings(SITE_URL='https://cdn.socialreach.test')
    @patch('apps.content_studio.services.instagram_publishing_service.time.sleep')
    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_instagram_two_step_image_container_and_publish(self, mock_req, mock_sleep):
        img = MediaLibraryService.upload_asset(self.biz, make_png_upload('ig.png'), user=self.user)
        mock_req.side_effect = [
            {'id': 'cnt_123'},
            {'status_code': 'IN_PROGRESS'},
            {'status_code': 'FINISHED'},
            {'id': 'ig_media_777'},
            {'id': 'ig_media_777', 'permalink': 'https://www.instagram.com/p/XYZ/'},
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='IG Photo',
            base_caption='Hello IG!',
            targets_data=[{
                'channel_connection_id': self.ig.id,
                'media_format': SocialPostTarget.MediaFormat.IMAGE,
                'asset_ids': [img.id],
            }],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'PUBLISHED')
        self.assertEqual(res[0]['provider_post_id'], 'ig_media_777')

        target = post.targets.first()
        target.refresh_from_db()
        self.assertEqual(target.provider_container_id, 'cnt_123')
        self.assertEqual(target.provider_permalink, 'https://www.instagram.com/p/XYZ/')
        # Verify media_publish used retry_on_timeout=False
        pub_call = mock_req.call_args_list[3]
        self.assertEqual(pub_call.args[1], 'ig_88/media_publish')
        self.assertFalse(pub_call.kwargs['retry_on_timeout'])

    @override_settings(SITE_URL='https://cdn.socialreach.test')
    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_instagram_carousel_and_reel_flow(self, mock_req):
        img1 = MediaLibraryService.upload_asset(self.biz, make_png_upload('c1.png'), user=self.user)
        vid1 = MediaLibraryService.upload_asset(self.biz, make_mp4_upload('c2.mp4'), user=self.user)
        mock_req.side_effect = [
            {'id': 'child_img_1'},
            {'id': 'child_vid_2'},
            {'status_code': 'FINISHED'},
            {'id': 'parent_car_3'},
            {'status_code': 'FINISHED'},
            {'id': 'ig_carousel_900'},
            {'permalink': 'https://instagram.com/p/car900'},
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='IG Carousel',
            base_caption='Mixed carousel',
            targets_data=[{
                'channel_connection_id': self.ig.id,
                'media_format': SocialPostTarget.MediaFormat.CAROUSEL,
                'asset_ids': [img1.id, vid1.id],
            }],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'PUBLISHED')

    @override_settings(SITE_URL='http://localhost:8000')
    def test_instagram_requires_public_https_media_url(self):
        img = MediaLibraryService.upload_asset(self.biz, make_png_upload('local.png'), user=self.user)
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Localhost URL Fail',
            base_caption='Caption',
            targets_data=[{
                'channel_connection_id': self.ig.id,
                'media_format': SocialPostTarget.MediaFormat.IMAGE,
                'asset_ids': [img.id],
            }],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'FAILED')
        self.assertIn('publicly reachable HTTPS', res[0]['error'])
