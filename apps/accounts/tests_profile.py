from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from apps.businesses.models import Business, BusinessMembership

User = get_user_model()


class UserProfileViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='profile@example.com',
            password='Password123!',
            first_name='Profile',
            last_name='User',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz = Business.objects.create(
            name='Profile Agency',
            email='profile@business.com',
            owner=self.user,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz,
            user=self.user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

    def login_user(self):
        self.client.login(email=self.user.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_profile_view_loads(self):
        self.login_user()
        response = self.client.get(reverse('user_profile'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Profile')

    def test_profile_requires_login(self):
        response = self.client.get(reverse('user_profile'))
        self.assertRedirects(response, '/login/?next=/profile/')

    def test_profile_update(self):
        self.login_user()
        data = {
            'first_name': 'Updated',
            'last_name': 'Name',
            'phone_number': '+1800500HELP',
        }
        response = self.client.post(reverse('user_profile'), data)
        self.assertEqual(response.status_code, 302)

        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Updated')
        self.assertEqual(self.user.phone_number, '+1800500HELP')
