from django.db import IntegrityError, transaction

from apps.content_studio.models import (
    ContentStudioSettings,
    SocialContentCategory,
    SocialPost,
    SocialPostTarget,
)
from apps.content_studio.services import SocialAccountCapabilityService
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    make_business,
    make_fb_connection,
    make_ig_connection,
    make_user,
)
from apps.integrations.models import ChannelConnection
from apps.integrations.services.facebook_oauth_service import (
    FACEBOOK_PUBLISHING_PERMISSIONS,
    FACEBOOK_REQUIRED_PERMISSIONS,
    FacebookOAuthService,
)
from apps.integrations.services.instagram_oauth_service import (
    INSTAGRAM_PUBLISHING_PERMISSIONS,
    INSTAGRAM_REQUIRED_PERMISSIONS,
    InstagramOAuthService,
)


class ContentStudioModelAndAccountTests(ContentStudioTestCase):
    def setUp(self):
        self.user = make_user('owner@example.com')
        self.biz = make_business('Acme Corp', self.user)

    def test_category_unique_slug_and_settings_creation(self):
        c1 = SocialContentCategory.objects.create(business=self.biz, name='Product Launch')
        c2 = SocialContentCategory.objects.create(business=self.biz, name='Product Launch!')
        self.assertEqual(c1.slug, 'product-launch')
        self.assertNotEqual(c1.slug, c2.slug)
        s = ContentStudioSettings.for_business(self.biz)
        self.assertFalse(s.is_publishing_suspended)
        self.assertTrue(s.require_separation_of_duties)

    def test_target_uniqueness_constraints(self):
        fb = make_fb_connection(self.biz)
        post = SocialPost.objects.create(business=self.biz, title='Post 1', base_caption='Hello', created_by=self.user)
        t1 = SocialPostTarget.objects.create(
            business=self.biz,
            post=post,
            channel_connection=fb,
            platform=SocialPostTarget.Platform.FACEBOOK,
            idempotency_key='idem-1',
            provider_post_id='fb_123',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SocialPostTarget.objects.create(
                    business=self.biz,
                    post=post,
                    channel_connection=fb,
                    platform=SocialPostTarget.Platform.FACEBOOK,
                )

        post2 = SocialPost.objects.create(business=self.biz, title='Post 2', base_caption='Hi', created_by=self.user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SocialPostTarget.objects.create(
                    business=self.biz,
                    post=post2,
                    channel_connection=fb,
                    platform=SocialPostTarget.Platform.FACEBOOK,
                    idempotency_key='idem-1',
                )
        self.assertIsNotNone(t1.id)

    def test_oauth_opt_in_publishing_scopes_preserve_messaging_defaults(self):
        from django.test import RequestFactory, override_settings

        self.assertNotIn('pages_manage_posts', FACEBOOK_REQUIRED_PERMISSIONS)
        self.assertIn('pages_manage_posts', FACEBOOK_PUBLISHING_PERMISSIONS)
        self.assertNotIn('instagram_business_content_publish', INSTAGRAM_REQUIRED_PERMISSIONS)
        self.assertIn('instagram_business_content_publish', INSTAGRAM_PUBLISHING_PERMISSIONS)

        rf = RequestFactory()
        req = rf.get('/integrations/facebook/connect/')
        with override_settings(META_APP_ID='test-app-id'):
            url_msg = FacebookOAuthService.get_authorization_url(req, self.biz, self.user, include_publishing=False)
            url_pub = FacebookOAuthService.get_authorization_url(req, self.biz, self.user, include_publishing=True)
            self.assertNotIn('pages_manage_posts', url_msg)
            self.assertIn('pages_manage_posts', url_pub)

            ig_msg = InstagramOAuthService.get_authorization_url(req, self.biz, self.user, include_publishing=False)
            ig_pub = InstagramOAuthService.get_authorization_url(req, self.biz, self.user, include_publishing=True)
            self.assertNotIn('instagram_business_content_publish', ig_msg)
            self.assertIn('instagram_business_content_publish', ig_pub)

    def test_facebook_account_capability_checks(self):
        fb_ready = make_fb_connection(self.biz, page_id='fb1', publish_ready=True)
        fb_msg_only = make_fb_connection(self.biz, page_id='fb2', publish_ready=False)
        fb_disc = make_fb_connection(self.biz, page_id='fb3', status=ChannelConnection.Status.DISCONNECTED)
        fb_no_tok = make_fb_connection(self.biz, page_id='fb4', token='')

        cap_ready = SocialAccountCapabilityService.evaluate_connection(fb_ready)
        self.assertTrue(cap_ready.can_publish)
        self.assertEqual(cap_ready.permission_status, 'READY')
        self.assertIn('TEXT', cap_ready.supported_formats)

        cap_msg = SocialAccountCapabilityService.evaluate_connection(fb_msg_only)
        self.assertFalse(cap_msg.can_publish)
        self.assertEqual(cap_msg.permission_status, 'MISSING_PERMISSIONS')
        self.assertIn('pages_manage_posts', cap_msg.missing_permissions)

        cap_disc = SocialAccountCapabilityService.evaluate_connection(fb_disc)
        self.assertFalse(cap_disc.can_publish)
        self.assertEqual(cap_disc.permission_status, 'DISCONNECTED')

        cap_tok = SocialAccountCapabilityService.evaluate_connection(fb_no_tok)
        self.assertFalse(cap_tok.can_publish)
        self.assertEqual(cap_tok.permission_status, 'TOKEN_MISSING')

    def test_instagram_account_capability_checks(self):
        ig_biz = make_ig_connection(self.biz, ig_id='ig1', account_type='BUSINESS', publish_ready=True)
        ig_personal = make_ig_connection(self.biz, ig_id='ig2', account_type='PERSONAL', publish_ready=True)
        ig_no_perm = make_ig_connection(self.biz, ig_id='ig3', account_type='CREATOR', publish_ready=False)
        ig_login = make_ig_connection(
            self.biz, ig_id='ig4', account_type='BUSINESS', publish_ready=True, auth_method='instagram_login'
        )

        c_biz = SocialAccountCapabilityService.evaluate_connection(ig_biz)
        self.assertTrue(c_biz.can_publish)
        self.assertNotIn('TEXT', c_biz.supported_formats)
        self.assertIn('REEL', c_biz.supported_formats)

        c_pers = SocialAccountCapabilityService.evaluate_connection(ig_personal)
        self.assertFalse(c_pers.can_publish)
        self.assertEqual(c_pers.permission_status, 'ACCOUNT_UNSUPPORTED')

        c_noperm = SocialAccountCapabilityService.evaluate_connection(ig_no_perm)
        self.assertFalse(c_noperm.can_publish)
        self.assertEqual(c_noperm.permission_status, 'MISSING_PERMISSIONS')

        c_login = SocialAccountCapabilityService.evaluate_connection(ig_login)
        self.assertTrue(c_login.can_publish)
