from datetime import timedelta
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from apps.businesses.models import Business, BusinessMembership
from apps.team_management.models import TeamInvitation

User = get_user_model()


class TeamManagementTests(TestCase):
    def setUp(self):
        self.client = Client()

        self.owner = User.objects.create_user(
            email='owner@company.com',
            password='Password123!',
            first_name='Owner',
            last_name='User',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz = Business.objects.create(
            name='Company HQ',
            email='hq@company.com',
            owner=self.owner,
            status=Business.Status.APPROVED,
        )
        self.owner_membership = BusinessMembership.objects.create(
            business=self.biz,
            user=self.owner,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.member = User.objects.create_user(
            email='agent@company.com',
            password='Password123!',
            first_name='Agent',
            last_name='Smith',
            role=User.Role.TEAM_MEMBER,
        )
        self.member_membership = BusinessMembership.objects.create(
            business=self.biz,
            user=self.member,
            role=BusinessMembership.Role.CUSTOMER_SUPPORT,
            status=BusinessMembership.Status.ACTIVE,
        )

    def login_user(self, user):
        self.client.login(email=user.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_team_list_view(self):
        self.login_user(self.owner)
        response = self.client.get(reverse('team_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'owner@company.com')
        self.assertContains(response, 'agent@company.com')

    def test_invite_team_member(self):
        self.login_user(self.owner)
        data = {
            'email': 'newinvite@company.com',
            'first_name': 'New',
            'last_name': 'Teammate',
            'role': BusinessMembership.Role.SALES_AGENT,
        }
        response = self.client.post(reverse('team_invite'), data)
        self.assertEqual(response.status_code, 302)

        invitation = TeamInvitation.objects.filter(email='newinvite@company.com').first()
        self.assertIsNotNone(invitation)
        self.assertEqual(invitation.role, BusinessMembership.Role.SALES_AGENT)
        self.assertEqual(invitation.status, TeamInvitation.Status.PENDING)
        self.assertTrue(invitation.is_valid)

    def test_update_team_member_role(self):
        self.login_user(self.owner)
        response = self.client.post(
            reverse('team_role_update', kwargs={'membership_id': self.member_membership.pk}),
            {'role': BusinessMembership.Role.MANAGER}
        )
        self.assertEqual(response.status_code, 302)
        self.member_membership.refresh_from_db()
        self.assertEqual(self.member_membership.role, BusinessMembership.Role.MANAGER)

    def test_cannot_demote_owner(self):
        self.login_user(self.owner)
        response = self.client.post(
            reverse('team_role_update', kwargs={'membership_id': self.owner_membership.pk}),
            {'role': BusinessMembership.Role.READ_ONLY}
        )
        self.assertEqual(response.status_code, 302)
        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.role, BusinessMembership.Role.BUSINESS_ADMIN)

    def test_toggle_member_status(self):
        self.login_user(self.owner)
        # Suspend
        response = self.client.post(reverse('team_status_toggle', kwargs={'membership_id': self.member_membership.pk}))
        self.assertEqual(response.status_code, 302)
        self.member_membership.refresh_from_db()
        self.assertEqual(self.member_membership.status, BusinessMembership.Status.SUSPENDED)

        # Reactivate
        response = self.client.post(reverse('team_status_toggle', kwargs={'membership_id': self.member_membership.pk}))
        self.assertEqual(response.status_code, 302)
        self.member_membership.refresh_from_db()
        self.assertEqual(self.member_membership.status, BusinessMembership.Status.ACTIVE)

    def test_accept_invitation_creates_user_and_membership(self):
        invitation = TeamInvitation.objects.create(
            business=self.biz,
            email='brandnew@external.com',
            first_name='Brand',
            last_name='New',
            role=BusinessMembership.Role.CONTENT_MANAGER,
            invited_by=self.owner,
        )

        accept_url = reverse('team_invitation_accept', kwargs={'token': invitation.token})
        # GET form
        response = self.client.get(accept_url)
        self.assertEqual(response.status_code, 200)

        # POST registration
        post_data = {
            'first_name': 'Brand',
            'last_name': 'New',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        }
        post_response = self.client.post(accept_url, post_data)
        self.assertEqual(post_response.status_code, 302)

        created_user = User.objects.filter(email='brandnew@external.com').first()
        self.assertIsNotNone(created_user)
        self.assertTrue(created_user.is_email_verified)

        membership = BusinessMembership.objects.filter(business=self.biz, user=created_user).first()
        self.assertIsNotNone(membership)
        self.assertEqual(membership.role, BusinessMembership.Role.CONTENT_MANAGER)
        self.assertEqual(membership.status, BusinessMembership.Status.ACTIVE)

        invitation.refresh_from_db()
        self.assertEqual(invitation.status, TeamInvitation.Status.ACCEPTED)
