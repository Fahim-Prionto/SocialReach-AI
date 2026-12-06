from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from apps.businesses.models import Business, BusinessMembership
from apps.notifications.models import Notification

User = get_user_model()


class NotificationTests(TestCase):
    def setUp(self):
        self.client = Client()

        self.user_a = User.objects.create_user(
            email='alice@example.com',
            password='Password123!',
            first_name='Alice',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_a = Business.objects.create(
            name='Alpha Agency',
            email='alpha@example.com',
            owner=self.user_a,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz_a,
            user=self.user_a,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.user_b = User.objects.create_user(
            email='bob@example.com',
            password='Password123!',
            first_name='Bob',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_b = Business.objects.create(
            name='Beta Inc',
            email='beta@example.com',
            owner=self.user_b,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz_b,
            user=self.user_b,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        self.notif_a1 = Notification.objects.create(
            recipient=self.user_a,
            business=self.biz_a,
            title='New Lead Alert',
            message='Alice received a lead',
            is_read=False,
        )
        self.notif_a2 = Notification.objects.create(
            recipient=self.user_a,
            business=self.biz_a,
            title='Campaign Finished',
            message='Campaign completed',
            is_read=False,
        )
        self.notif_b = Notification.objects.create(
            recipient=self.user_b,
            business=self.biz_b,
            title='Bob Alert',
            message='Secret alert for Bob',
            is_read=False,
        )

    def login_user(self, user, business):
        self.client.login(email=user.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = business.id
        session.save()

    def test_notification_list_isolation(self):
        self.login_user(self.user_a, self.biz_a)
        response = self.client.get(reverse('notification_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'New Lead Alert')
        self.assertNotContains(response, 'Secret alert for Bob')

    def test_notification_mark_single_read(self):
        self.login_user(self.user_a, self.biz_a)
        response = self.client.post(reverse('notification_mark_read', kwargs={'pk': self.notif_a1.pk}))
        self.assertEqual(response.status_code, 302)

        self.notif_a1.refresh_from_db()
        self.assertTrue(self.notif_a1.is_read)

    def test_notification_mark_read_forbidden_for_other_user(self):
        self.login_user(self.user_a, self.biz_a)
        # Attempt to mark Bob's notification as read
        response = self.client.post(reverse('notification_mark_read', kwargs={'pk': self.notif_b.pk}))
        self.assertEqual(response.status_code, 404)
        self.notif_b.refresh_from_db()
        self.assertFalse(self.notif_b.is_read)

    def test_notification_mark_all_read(self):
        self.login_user(self.user_a, self.biz_a)
        response = self.client.post(reverse('notification_mark_all_read'))
        self.assertEqual(response.status_code, 302)

        self.assertEqual(Notification.objects.filter(recipient=self.user_a, is_read=False).count(), 0)
