from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.businesses.models import BusinessMembership
from apps.content_studio.models import ContentStudioSettings, SocialPost, SocialPostApproval
from apps.content_studio.services import (
    ContentApprovalService,
    ContentComposerService,
    ContentSchedulingService,
    SocialPublishingService,
)
from apps.content_studio.tests.conftest_helpers import (
    ContentStudioTestCase,
    add_member,
    make_business,
    make_fb_connection,
    make_user,
)


class ApprovalAndPermissionsTests(ContentStudioTestCase):
    def setUp(self):
        self.admin = make_user('admin@example.com', role=User.Role.BUSINESS_ADMIN)
        self.biz = make_business('Studio Biz', self.admin)
        add_member(self.biz, self.admin, BusinessMembership.Role.BUSINESS_ADMIN)

        self.creator = make_user('creator@example.com', role=User.Role.TEAM_MEMBER)
        add_member(self.biz, self.creator, BusinessMembership.Role.CONTENT_MANAGER)

        self.readonly = make_user('reader@example.com', role=User.Role.TEAM_MEMBER)
        add_member(self.biz, self.readonly, BusinessMembership.Role.READ_ONLY)

        self.other_owner = make_user('other@example.com', role=User.Role.BUSINESS_ADMIN)
        self.other_biz = make_business('Other Biz', self.other_owner)

        self.fb = make_fb_connection(self.biz)

    def test_separation_of_duties_and_approval_gate(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.creator,
            title='Needs Review',
            base_caption='Launch announcement',
            targets_data=[{
                'channel_connection_id': self.fb.id,
                'media_format': 'TEXT',
            }],
        )
        ContentApprovalService.submit_for_approval(post, self.creator)

        # Cannot schedule or publish before approval
        with self.assertRaises(ValidationError):
            ContentSchedulingService.schedule_post(
                post=post,
                scheduled_at=timezone.now() + timedelta(hours=2),
                user=self.admin,
            )
        with self.assertRaises(ValidationError):
            SocialPublishingService.publish_now(post, actor=self.admin)

        # Creator cannot self-approve
        with self.assertRaises(PermissionDenied):
            ContentApprovalService.approve_post(post, self.creator, comments='Self OK')

        # Business Admin can approve
        approved = ContentApprovalService.approve_post(post, self.admin, comments='Approved!')
        self.assertEqual(approved.status, SocialPost.Status.APPROVED)
        self.assertEqual(approved.approval_status, SocialPost.ApprovalStatus.APPROVED)
        self.assertEqual(SocialPostApproval.objects.filter(post=post).count(), 2)

    def test_reject_and_request_changes_lifecycle(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.creator,
            title='Draft v1',
            base_caption='First draft',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )
        ContentApprovalService.submit_for_approval(post, self.creator)
        ContentApprovalService.request_changes(post, self.admin, comments='Add link')
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.CHANGES_REQUESTED)

        ContentApprovalService.submit_for_approval(post, self.creator)
        ContentApprovalService.reject_post(post, self.admin, reason='Off-brand')
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.Status.REJECTED)

    def test_rbac_view_restrictions_and_cross_tenant_isolation(self):
        post = ContentComposerService.create_or_update_post(
            business=self.biz,
            user=self.creator,
            title='Tenant Secret Post',
            base_caption='Confidential',
            targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
        )

        # Read-only member can view list/detail but cannot create or edit
        self.client.force_login(self.readonly)
        r_dash = self.client.get(reverse('business_content_studio'))
        self.assertEqual(r_dash.status_code, 200)
        r_comp = self.client.get(reverse('content_studio_composer'))
        self.assertEqual(r_comp.status_code, 403)
        r_set = self.client.get(reverse('content_studio_settings'))
        self.assertEqual(r_set.status_code, 403)

        # Content manager cannot open governance settings (admin only)
        self.client.force_login(self.creator)
        r_set_cm = self.client.get(reverse('content_studio_settings'))
        self.assertEqual(r_set_cm.status_code, 403)

        # Cross-tenant owner gets 404 on another tenant's post
        self.client.force_login(self.other_owner)
        r_other = self.client.get(reverse('content_studio_post_detail', args=[post.id]))
        self.assertEqual(r_other.status_code, 404)

    @patch('apps.content_studio.signals.dispatch_content_automation_event')
    def test_signal_dispatches_automation_events_on_commit(self, mock_dispatch):
        with self.captureOnCommitCallbacks(execute=True):
            post = ContentComposerService.create_or_update_post(
                business=self.biz,
                user=self.creator,
                title='Auto Post',
                base_caption='Triggers automation',
                targets_data=[{'channel_connection_id': self.fb.id, 'media_format': 'TEXT'}],
            )
        mock_dispatch.assert_called()
        args = mock_dispatch.call_args[0]
        self.assertEqual(args[0], self.biz.id)
        self.assertEqual(args[1], 'CONTENT_CREATED')
