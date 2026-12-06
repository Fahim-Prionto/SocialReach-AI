from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from apps.businesses.models import Business, BusinessMembership

User = get_user_model()


class UnifiedInboxTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            email='inbox_owner@example.com',
            password='Password123!',
            first_name='Inbox',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz = Business.objects.create(
            name='Inbox Co',
            email='inbox@example.com',
            owner=self.owner,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz,
            user=self.owner,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

    def login_user(self):
        self.client.login(email=self.owner.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_inbox_view_loads(self):
        self.login_user()
        response = self.client.get(reverse('unified_inbox'))
        self.assertEqual(response.status_code, 200)

    def test_inbox_requires_login(self):
        response = self.client.get(reverse('unified_inbox'))
        self.assertRedirects(response, '/login/?next=/business/inbox/')

    def test_inbox_channel_filter(self):
        self.login_user()
        response = self.client.get(reverse('unified_inbox') + '?channel=whatsapp&status=open')
        self.assertEqual(response.status_code, 200)


class SubscriptionOverviewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            email='sub_owner@example.com',
            password='Password123!',
            first_name='Sub',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz = Business.objects.create(
            name='Sub Agency',
            email='sub@example.com',
            owner=self.owner,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz,
            user=self.owner,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

    def login_user(self):
        self.client.login(email=self.owner.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_subscription_overview_view_loads(self):
        self.login_user()
        response = self.client.get(reverse('subscription_overview'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Subscription')

    def test_subscription_requires_login(self):
        response = self.client.get(reverse('subscription_overview'))
        self.assertRedirects(response, '/login/?next=/business/subscription/')
