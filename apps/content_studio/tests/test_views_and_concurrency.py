import json
import threading
from datetime import timedelta
from unittest.mock import patch

from django.db import close_old_connections
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.campaigns.models import Campaign
from apps.content_studio.models import ContentStudioSettings, SocialPost, SocialPublishingAttempt
from apps.content_studio.services import ContentComposerService, SocialPublishingService
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    ContentStudioTransactionTestCase,
    make_business,
    make_fb_connection,
    make_png_upload,
    make_user,
)


class ContentStudioViewsAndSuperAdminTests(ContentStudioTestCase):
    def setUp(self):
        self.admin = make_user('viewadmin@example.com', role=User.Role.BUSINESS_ADMIN)
        self.biz = make_business('UI Biz', self.admin)
        self.fb = make_fb_connection(self.biz, page_id='pg_ui')
        self.superadmin = make_user('super@example.com', is_superuser=True)

    def test_all_business_pages_render_and_composer_flow(self):
        self.client.force_login(self.admin)

        for url_name in (
            'business_content_studio',
            'content_studio_calendar',
            'content_studio_composer',
            'content_studio_drafts',
            'content_studio_media',
            'content_studio_templates',
            'content_studio_accounts',
            'content_studio_analytics',
            'content_studio_settings',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"Expected 200 for {url_name}")

        # Upload image via view
        r_up = self.client.post(
            reverse('content_studio_media_upload'),
            {'file': make_png_upload('ui.png'), 'title': 'UI Banner'},
        )
        self.assertEqual(r_up.status_code, 302)

        # Create draft via composer POST
        r_comp = self.client.post(
            reverse('content_studio_composer'),
            {
                'title': 'UI Post',
                'base_caption': 'Created from UI',
                'base_hashtags': '#ui #test',
                'target_connections': [str(self.fb.id)],
                f'format_{self.fb.id}': 'TEXT',
                'timezone': 'UTC',
                'action': 'save_draft',
            },
        )
        self.assertEqual(r_comp.status_code, 302)
        post = SocialPost.objects.get(business=self.biz, title='UI Post')

        # Schedule via detail & reschedule via drag-drop API
        future = (timezone.now() + timedelta(days=2)).strftime('%Y-%m-%dT10:00')
        r_sched = self.client.post(
            reverse('content_studio_post_schedule', args=[post.id]),
            {'scheduled_datetime': future, 'timezone': 'UTC'},
        )
        self.assertEqual(r_sched.status_code, 302)

        new_day = (timezone.now() + timedelta(days=5)).date().isoformat()
        r_drag = self.client.post(
            reverse('content_studio_calendar_reschedule'),
            data=json.dumps({'post_id': post.id, 'new_date': new_day, 'timezone': 'UTC'}),
            content_type='application/json',
        )
        self.assertEqual(r_drag.status_code, 200)
        self.assertTrue(r_drag.json()['success'])

        # Copy to Campaign Draft cleanly creates DRAFT Campaign without auto-sending
        r_copy = self.client.post(reverse('content_studio_copy_to_campaign', args=[post.id]))
        self.assertEqual(r_copy.status_code, 302)
        camp = Campaign.objects.get(business=self.biz, name='Campaign: UI Post')
        self.assertEqual(camp.status, Campaign.Status.DRAFT)

    def test_superadmin_oversight_and_suspend_toggle(self):
        self.client.force_login(self.superadmin)
        resp = self.client.get(reverse('superadmin_content_studio'))
        self.assertEqual(resp.status_code, 200)

        r_tog = self.client.post(
            reverse('superadmin_content_studio_suspend_toggle', args=[self.biz.id]),
            {'reason': 'Audit test'},
        )
        self.assertEqual(r_tog.status_code, 302)
        self.assertTrue(ContentStudioSettings.for_business(self.biz).is_publishing_suspended)

        r_tog2 = self.client.post(reverse('superadmin_content_studio_suspend_toggle', args=[self.biz.id]))
        self.assertEqual(r_tog2.status_code, 302)
        self.assertFalse(ContentStudioSettings.for_business(self.biz).is_publishing_suspended)


class ContentStudioPostgreSQLConcurrencyTests(ContentStudioTransactionTestCase):
    """Verifies atomic row-level locking under concurrent worker claims on PostgreSQL."""

    def test_concurrent_claim_due_targets_claims_only_once(self):
        user = make_user('conc@example.com')
        biz = make_business('Conc Biz', user)
        fb = make_fb_connection(biz, page_id='pg_conc')

        post = ContentComposerService.create_or_update_post(
            business=biz,
            user=user,
            title='Concurrent Claim Post',
            base_caption='Only once!',
            targets_data=[{'channel_connection_id': fb.id, 'media_format': 'TEXT'}],
        )
        target = post.targets.first()
        past_due = timezone.now() - timedelta(minutes=1)
        post.status = SocialPost.Status.SCHEDULED
        post.scheduled_at = past_due
        post.save()
        target.status = 'SCHEDULED'
        target.scheduled_at = past_due
        target.save()

        claims = []
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        def worker(name):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                res = SocialPublishingService.claim_due_targets(limit=10, worker_id=name)
                with lock:
                    claims.extend(res)
            finally:
                close_old_connections()

        t1 = threading.Thread(target=worker, args=('worker-1',))
        t2 = threading.Thread(target=worker, args=('worker-2',))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        # Exactly ONE worker claims the due target across concurrent PostgreSQL transactions
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0][0], target.id)

        with patch('apps.integrations.services.meta_base_client.MetaBaseClient.request', return_value={'id': 'pg_conc_1'}):
            out = SocialPublishingService.dispatch_claimed_target(claims[0][0], claims[0][1])
            self.assertEqual(out['status'], 'PUBLISHED')
            # Second dispatch with stale token is safely ignored
            stale = SocialPublishingService.dispatch_claimed_target(claims[0][0], 'wrong-token')
            self.assertTrue(stale['skipped'])

        self.assertEqual(SocialPublishingAttempt.objects.filter(target=target).count(), 1)
