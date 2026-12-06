from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.db.utils import IntegrityError
from django.urls import reverse
from django.core import mail
from .models import Business, BusinessMembership

User = get_user_model()


class BusinessModelTests(TestCase):
    """
    Tests for Business and BusinessMembership models.
    """

    def setUp(self):
        self.owner = User.objects.create_user(
            email='business_owner@example.com',
            password='OwnerPassword123!',
            first_name='Owner',
            last_name='User',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.team_member = User.objects.create_user(
            email='member@example.com',
            password='MemberPassword123!',
            first_name='Member',
            last_name='User',
            role=User.Role.TEAM_MEMBER,
        )

    def test_create_business_auto_generates_slug(self):
        business = Business.objects.create(
            name='Acme Marketing AI',
            email='contact@acme.com',
            owner=self.owner,
        )
        self.assertEqual(business.slug, 'acme-marketing-ai')
        self.assertEqual(business.status, Business.Status.PENDING)
        self.assertTrue(business.is_active)
        self.assertFalse(business.is_approved)

    def test_business_approval_property(self):
        business = Business.objects.create(
            name='Approved Agency',
            email='agency@example.com',
            owner=self.owner,
            status=Business.Status.APPROVED,
            is_active=True,
        )
        self.assertTrue(business.is_approved)

    def test_create_membership_successful(self):
        business = Business.objects.create(
            name='Delta Enterprises',
            email='delta@example.com',
            owner=self.owner,
        )
        membership = BusinessMembership.objects.create(
            business=business,
            user=self.team_member,
            role=BusinessMembership.Role.MANAGER,
            status=BusinessMembership.Status.ACTIVE,
        )
        self.assertEqual(membership.role, BusinessMembership.Role.MANAGER)
        self.assertEqual(membership.status, BusinessMembership.Status.ACTIVE)
        self.assertIn(membership, business.memberships.all())

    def test_duplicate_membership_prevented(self):
        business = Business.objects.create(
            name='Echo Corp',
            email='echo@example.com',
            owner=self.owner,
        )
        BusinessMembership.objects.create(
            business=business,
            user=self.team_member,
            role=BusinessMembership.Role.READ_ONLY,
        )
        with self.assertRaises(IntegrityError):
            BusinessMembership.objects.create(
                business=business,
                user=self.team_member,
                role=BusinessMembership.Role.MANAGER,
            )

    def test_unique_slug_generation_when_name_collides(self):
        b1 = Business.objects.create(
            name='Unique Brand',
            email='b1@example.com',
            owner=self.owner,
        )
        b2 = Business.objects.create(
            name='Unique Brand',
            email='b2@example.com',
            owner=self.owner,
        )
        self.assertEqual(b1.slug, 'unique-brand')
        self.assertEqual(b2.slug, 'unique-brand-1')


class TenantIsolationTests(TestCase):
    """
    Tests for tenant boundary enforcement and business selection.
    """

    def setUp(self):
        self.client = Client()
        self.password = 'TenantPassword123!'
        
        self.user_a = User.objects.create_user(
            email='user_a@tenant.com',
            password=self.password,
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_a = Business.objects.create(
            name='Business Alpha',
            email='alpha@test.com',
            owner=self.user_a,
            status=Business.Status.APPROVED,
            is_active=True,
        )
        BusinessMembership.objects.create(
            business=self.biz_a,
            user=self.user_a,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.user_b = User.objects.create_user(
            email='user_b@tenant.com',
            password=self.password,
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_b = Business.objects.create(
            name='Business Beta',
            email='beta@test.com',
            owner=self.user_b,
            status=Business.Status.APPROVED,
            is_active=True,
        )
        BusinessMembership.objects.create(
            business=self.biz_b,
            user=self.user_b,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

    def test_user_can_access_own_business_dashboard(self):
        self.client.login(email='user_a@tenant.com', password=self.password)
        # Select Biz A
        session = self.client.session
        session['current_business_id'] = self.biz_a.id
        session.save()

        response = self.client.get(reverse('business_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Business Alpha')

    def test_user_cannot_access_foreign_business_via_session_tampering(self):
        # Give user_a a second business so they don't auto-resolve to a single business
        biz_a2 = Business.objects.create(
            name='Business Alpha Two',
            email='alpha2@test.com',
            owner=self.user_a,
            status=Business.Status.APPROVED,
            is_active=True,
        )
        BusinessMembership.objects.create(
            business=biz_a2,
            user=self.user_a,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.client.login(email='user_a@tenant.com', password=self.password)
        # Try to set session to Biz B (user A is not a member)
        session = self.client.session
        session['current_business_id'] = self.biz_b.id
        session.save()

        # TenantMiddleware should detect missing membership, clear session key, and redirect to business_select
        response = self.client.get(reverse('business_dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('business_select'))

    def test_pending_business_redirected_to_pending_view(self):
        # Create user with pending business
        pending_user = User.objects.create_user(
            email='pending_owner@test.com',
            password=self.password,
            role=User.Role.BUSINESS_ADMIN,
        )
        pending_biz = Business.objects.create(
            name='Pending Business Ltd',
            email='pending@test.com',
            owner=pending_user,
            status=Business.Status.PENDING,
            is_active=False,
        )
        BusinessMembership.objects.create(
            business=pending_biz,
            user=pending_user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.client.login(email='pending_owner@test.com', password=self.password)
        session = self.client.session
        session['current_business_id'] = pending_biz.id
        session.save()

        response = self.client.get(reverse('business_dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('business_pending'))

    def test_suspended_business_denied_access(self):
        self.biz_a.status = Business.Status.SUSPENDED
        self.biz_a.is_active = False
        self.biz_a.save()

        self.client.login(email='user_a@tenant.com', password=self.password)
        session = self.client.session
        session['current_business_id'] = self.biz_a.id
        session.save()

        response = self.client.get(reverse('business_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'business/access_denied.html')


class SuperAdminApprovalWorkflowTests(TestCase):
    """
    Tests for Super Admin reviewing, approving, suspending, and rejecting businesses.
    """

    def setUp(self):
        self.client = Client()
        self.superadmin = User.objects.create_superuser(
            email='admin@platform.com',
            password='AdminPassword123!',
        )
        self.owner = User.objects.create_user(
            email='owner@client.com',
            password='OwnerPassword123!',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.business = Business.objects.create(
            name='Client Growth Corp',
            email='contact@growth.com',
            owner=self.owner,
            status=Business.Status.PENDING,
            is_active=False,
        )
        BusinessMembership.objects.create(
            business=self.business,
            user=self.owner,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

    def test_superadmin_can_view_businesses_list(self):
        self.client.login(email='admin@platform.com', password='AdminPassword123!')
        response = self.client.get(reverse('superadmin_businesses'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Client Growth Corp')

    def test_superadmin_can_filter_pending_businesses(self):
        self.client.login(email='admin@platform.com', password='AdminPassword123!')
        response = self.client.get(reverse('superadmin_businesses') + '?status=PENDING')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Client Growth Corp')

    def test_superadmin_can_approve_business(self):
        self.client.login(email='admin@platform.com', password='AdminPassword123!')
        response = self.client.post(
            reverse('superadmin_business_action', kwargs={'pk': self.business.pk}),
            {'action': 'approve'}
        )
        self.assertEqual(response.status_code, 302)

        self.business.refresh_from_db()
        self.assertEqual(self.business.status, Business.Status.APPROVED)
        self.assertTrue(self.business.is_active)
        self.assertTrue(self.business.is_approved)

        # Confirm notification email was sent to owner
        self.assertTrue(len(mail.outbox) >= 1)
        self.assertIn('approved', mail.outbox[-1].subject.lower())

    def test_superadmin_can_suspend_business(self):
        self.business.status = Business.Status.APPROVED
        self.business.is_active = True
        self.business.save()

        self.client.login(email='admin@platform.com', password='AdminPassword123!')
        response = self.client.post(
            reverse('superadmin_business_action', kwargs={'pk': self.business.pk}),
            {'action': 'suspend'}
        )
        self.assertEqual(response.status_code, 302)

        self.business.refresh_from_db()
        self.assertEqual(self.business.status, Business.Status.SUSPENDED)
        self.assertFalse(self.business.is_active)

    def test_non_superadmin_cannot_execute_approval_actions(self):
        # Business admin attempting superadmin action
        self.client.login(email='owner@client.com', password='OwnerPassword123!')
        response = self.client.post(
            reverse('superadmin_business_action', kwargs={'pk': self.business.pk}),
            {'action': 'approve'}
        )
        self.assertEqual(response.status_code, 403)
        self.business.refresh_from_db()
        self.assertEqual(self.business.status, Business.Status.PENDING)
