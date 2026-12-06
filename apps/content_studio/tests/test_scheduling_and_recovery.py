from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.ai_assistant.models import AIUsageLog
from apps.content_studio.models import (
    ContentStudioSettings,
    SocialPost,
    SocialPostInsight,
    SocialPostTarget,
    SocialPublishingAttempt,
)
from apps.content_studio.services import (
    AIContentStudioService,
    ContentAnalyticsService,
    ContentCalendarService,
    ContentComposerService,
    ContentSchedulingService,
    SocialPublishingService,
)
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    make_business,
    make_fb_connection,
    make_user,
)
from apps.integrations.services.meta_base_client import MetaAPIError, MetaAmbiguousTimeoutError


class SchedulingRecoveryAIAndAnalyticsTests(ContentStudioTestCase):
    def setUp(self):
        self.user = make_user('sched@example.com')
        self.biz = make_business('Sched Biz', self.user)
        self.fb = make_fb_connection(self.biz, page_id='pg_sched')

    def test_timezone_scheduling_and_published_reschedule_blocked(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Dhaka Scheduled',
            base_caption='Good morning Dhaka!',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )

        # Past datetime rejected
        with self.assertRaises(ValidationError):
            ContentSchedulingService.schedule_post(
                post=post,
                scheduled_at=timezone.now() - timedelta(minutes=10),
                user=self.user,
            )

        future_local = (timezone.now() + timedelta(hours=10)).replace(tzinfo=None)
        scheduled = ContentSchedulingService.schedule_post(
            post=post,
            scheduled_at=future_local,
            tz_name='Asia/Dhaka',
            user=self.user,
        )
        self.assertEqual(scheduled.status, SocialPost.Status.SCHEDULED)
        self.assertEqual(scheduled.timezone, 'Asia/Dhaka')

        cal = ContentCalendarService.get_calendar_data(
            business=self.biz,
            view_mode='list',
            tz_name='Asia/Dhaka',
        )
        self.assertTrue(any(ev['id'] == post.id for ev in cal['events']))

        # Simulate published -> cannot reschedule
        post.status = SocialPost.Status.PUBLISHED
        post.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            ContentSchedulingService.reschedule_post(
                post=post,
                new_scheduled_at=timezone.now() + timedelta(days=1),
                user=self.user,
            )

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_ambiguous_timeout_does_not_auto_retry_and_is_excluded_from_recovery(self, mock_req):
        mock_req.side_effect = MetaAmbiguousTimeoutError("Read timed out", status_code=0)
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Ambiguous Post',
            base_caption='Timeout test',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'UNKNOWN')

        target = post.targets.first()
        target.refresh_from_db()
        self.assertEqual(target.dispatch_outcome, SocialPostTarget.DispatchOutcome.UNKNOWN)
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.PUBLISHING)

        att = target.attempts.first()
        self.assertEqual(att.retry_decision, SocialPublishingAttempt.RetryDecision.RECONCILE_REQUIRED)

        # Recovery sweep must NOT requeue UNKNOWN target
        rec = SocialPublishingService.recover_stalled_targets()
        self.assertEqual(rec['recovered'], 0)
        self.assertEqual(rec['unknown_awaiting_reconciliation'], 1)

        # Manual retry blocked unless confirmed not published
        with self.assertRaises(ValidationError):
            SocialPublishingService.retry_target(target, actor=self.user, confirm_not_published=False)

        SocialPublishingService.retry_target(target, actor=self.user, confirm_not_published=True)
        target.refresh_from_db()
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.SCHEDULED)

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_retryable_failure_then_lease_recovery(self, mock_req):
        mock_req.side_effect = MetaAPIError("Rate limit", status_code=429, error_code=4)
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Retryable Post',
            base_caption='Retry me',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        res = SocialPublishingService.publish_now(post, actor=self.user)
        self.assertEqual(res[0]['status'], 'RETRY_SCHEDULED')

        target = post.targets.first()
        target.refresh_from_db()
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.SCHEDULED)
        self.assertIsNotNone(target.next_retry_at)

        # Simulate expired lease on another target
        target.status = SocialPostTarget.TargetStatus.PUBLISHING
        target.dispatch_outcome = SocialPostTarget.DispatchOutcome.NONE
        target.lease_expires_at = timezone.now() - timedelta(minutes=5)
        target.save()

        rec = SocialPublishingService.recover_stalled_targets()
        self.assertEqual(rec['recovered'], 1)
        target.refresh_from_db()
        self.assertEqual(target.status, SocialPostTarget.TargetStatus.SCHEDULED)

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_pre_publish_cancellation_and_superadmin_suspension(self, mock_req):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Cancel Test',
            base_caption='Should abort',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        ContentSchedulingService.schedule_post(
            post=post,
            scheduled_at=timezone.now() + timedelta(hours=1),
            user=self.user,
        )
        ContentSchedulingService.cancel_post(post=post, user=self.user, reason='Changed plan')
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.CANCELLED)
        self.assertEqual(mock_req.call_count, 0)

        # Super Admin suspension blocks publish_now and scheduling
        s = ContentStudioSettings.for_business(self.biz)
        s.is_publishing_suspended = True
        s.suspension_reason = 'Policy check'
        s.save()

        post2 = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Suspended Post',
            base_caption='Blocked',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        with self.assertRaises(ValidationError):
            SocialPublishingService.publish_now(post2, actor=self.user)

    @patch('apps.content_studio.services.ai_content_service.AIEngine.get_provider_for_business')
    def test_ai_caption_and_hashtag_services(self, mock_get_provider):
        fake_provider = SimpleNamespace(
            complete=lambda **kwargs: SimpleNamespace(
                text="CAPTION:\nLaunch week is live at Sched Biz!\nCTA:\nShop today\nHASHTAGS:\n#Launch #SocialReach #Promo",
                tokens_prompt=50,
                tokens_completion=40,
                model_name='gpt-4o-mini',
            )
        )
        mock_get_provider.return_value = fake_provider

        res = AIContentStudioService.generate_caption(
            business=self.biz,
            prompt='Announce spring sale',
            user=self.user,
        )
        self.assertTrue(res['success'])
        self.assertTrue(res['requires_human_review'])
        self.assertIn('Launch', res['hashtags'])
        self.assertEqual(AIUsageLog.objects.filter(business=self.biz).count(), 1)

        ht = AIContentStudioService.generate_hashtags(business=self.biz, topic='Spring sale', user=self.user)
        self.assertTrue(ht['success'])
        self.assertTrue(len(ht['hashtags']) >= 1)

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_analytics_distinguishes_local_vs_provider_metrics(self, mock_req):
        mock_req.side_effect = [
            {'id': 'page_pub_1'},
            {'permalink_url': 'https://facebook.com/page_pub_1'},
            # Insights fetch calls (Meta Graph API v22.0+):
            {'reactions': {'summary': {'total_count': 24}}, 'comments': {'summary': {'total_count': 5}}, 'shares': {'count': 3}},
            {'data': [{'name': 'post_media_view', 'values': [{'value': 320}]}]},
        ]
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.user,
            title='Analytics Post',
            base_caption='Track me',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        SocialPublishingService.publish_now(post, actor=self.user)
        target = post.targets.first()
        ins = ContentAnalyticsService.refresh_target_insights(target)
        self.assertEqual(ins.metric_source, SocialPostInsight.MetricSource.META_GRAPH_API)
        self.assertEqual(ins.video_views, 320)
        self.assertEqual(ins.likes_reactions, 24)

        report = ContentAnalyticsService.get_analytics_report(self.biz, days=30)
        self.assertEqual(report['local_metrics']['metric_source'], 'LOCAL_PLATFORM_RECORDS')
        self.assertEqual(report['provider_metrics']['metric_source'], 'META_GRAPH_API')
        self.assertEqual(report['provider_metrics']['total_video_views'], 320)
