from django.test import TestCase, Client
from django.contrib.auth import get_user_model, authenticate
from django.db.utils import IntegrityError
from django.urls import reverse
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.core import mail

from apps.accounts.tokens import email_verification_token
from apps.businesses.models import Business, BusinessMembership

User = get_user_model()


class CustomUserManagerTests(TestCase):
    """
    Tests for custom UserManager methods: create_user and create_superuser.
    """

    def test_create_user_with_email_successful(self):
        user = User.objects.create_user(
            email='user@example.com',
            password='ComplexPassword123!',
            first_name='John',
            last_name='Doe',
        )
        self.assertEqual(user.email, 'user@example.com')
        self.assertTrue(user.check_password('ComplexPassword123!'))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_email_verified)
        self.assertEqual(user.role, User.Role.TEAM_MEMBER)
        self.assertEqual(user.get_full_name(), 'John Doe')
        self.assertEqual(user.get_short_name(), 'John')
        self.assertEqual(str(user), 'user@example.com')

    def test_create_user_email_normalized(self):
        user = User.objects.create_user(
            email='TEST@EXAMPLE.COM',
            password='Password123!',
        )
        self.assertEqual(user.email, 'TEST@example.com')

    def test_create_user_without_email_raises_error(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email='', password='Password123!')

    def test_create_superuser_successful(self):
        admin = User.objects.create_superuser(
            email='admin@example.com',
            password='AdminPassword123!',
        )
        self.assertEqual(admin.email, 'admin@example.com')
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.is_active)
        self.assertTrue(admin.is_email_verified)
        self.assertEqual(admin.role, User.Role.SUPER_ADMIN)
        self.assertTrue(admin.is_super_admin)

    def test_create_superuser_invalid_flags_raises_error(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email='admin2@example.com',
                password='AdminPassword123!',
                is_staff=False,
            )
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email='admin3@example.com',
                password='AdminPassword123!',
                is_superuser=False,
            )

    def test_duplicate_email_raises_integrity_error(self):
        User.objects.create_user(
            email='duplicate@example.com',
            password='Password123!',
        )
        with self.assertRaises(IntegrityError):
            User.objects.create_user(
                email='duplicate@example.com',
                password='AnotherPassword123!',
            )

    def test_password_is_never_stored_in_plaintext(self):
        raw_password = 'SecretPassword123!'
        user = User.objects.create_user(
            email='plaintest@example.com',
            password=raw_password,
        )
        self.assertNotEqual(user.password, raw_password)
        self.assertTrue(user.password.startswith('pbkdf2_') or user.password.startswith('argon2'))


class AuthenticationViewTests(TestCase):
    """
    Tests for login, logout, and session handling.
    """

    def setUp(self):
        self.client = Client()
        self.password = 'StrongSecret123!'
        self.active_user = User.objects.create_user(
            email='active@example.com',
            password=self.password,
            role=User.Role.BUSINESS_ADMIN,
        )
        self.active_biz = Business.objects.create(
            name='Active Corp',
            email='active@biz.com',
            owner=self.active_user,
            status=Business.Status.APPROVED,
            is_active=True,
        )
        BusinessMembership.objects.create(
            business=self.active_biz,
            user=self.active_user,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )
        self.inactive_user = User.objects.create_user(
            email='inactive@example.com',
            password=self.password,
            role=User.Role.BUSINESS_ADMIN,
            is_active=False,
        )

    def test_login_get_renders_page(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'authentication/login.html')

    def test_login_post_correct_credentials(self):
        response = self.client.post(reverse('login'), {
            'email': 'active@example.com',
            'password': self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('business_dashboard'))

    def test_login_post_incorrect_password(self):
        response = self.client.post(reverse('login'), {
            'email': 'active@example.com',
            'password': 'WrongPassword123!',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid email or password')

    def test_login_post_inactive_user(self):
        response = self.client.post(reverse('login'), {
            'email': 'inactive@example.com',
            'password': self.password,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your account has been deactivated.')

    def test_already_authenticated_user_redirected_from_login(self):
        self.client.login(email='active@example.com', password=self.password)
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('business_dashboard'))

    def test_logout_post_clears_session(self):
        self.client.login(email='active@example.com', password=self.password)
        response = self.client.post(reverse('logout'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('login'))
        # Confirm user is logged out
        dashboard_response = self.client.get(reverse('business_dashboard'))
        self.assertEqual(dashboard_response.status_code, 302)


class RegistrationViewTests(TestCase):
    """
    Tests for business onboarding and owner registration.
    """

    def setUp(self):
        self.client = Client()

    def test_successful_business_registration(self):
        data = {
            'business_name': 'Acme AI Agency',
            'first_name': 'Sarah',
            'last_name': 'Connor',
            'email': 'sarah@acmeagency.com',
            'phone_number': '+1234567890',
            'password1': 'SecurePass123!@#',
            'password2': 'SecurePass123!@#',
            'accept_terms': True,
        }
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('registration_success'))

        # Verify User created with BUSINESS_ADMIN role
        user = User.objects.get(email='sarah@acmeagency.com')
        self.assertEqual(user.role, User.Role.BUSINESS_ADMIN)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_email_verified)

        # Verify Business created in PENDING status
        business = Business.objects.get(name='Acme AI Agency')
        self.assertEqual(business.owner, user)
        self.assertEqual(business.status, Business.Status.PENDING)
        self.assertFalse(business.is_active)

        # Verify Membership created with BUSINESS_ADMIN
        membership = BusinessMembership.objects.get(business=business, user=user)
        self.assertEqual(membership.role, BusinessMembership.Role.BUSINESS_ADMIN)
        self.assertEqual(membership.status, BusinessMembership.Status.ACTIVE)

        # Verify verification email was sent
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify your email', mail.outbox[0].subject)

    def test_duplicate_email_registration_rejected(self):
        User.objects.create_user(email='existing@company.com', password='Password123!')
        data = {
            'business_name': 'New Biz',
            'first_name': 'Alex',
            'last_name': 'Smith',
            'email': 'existing@company.com',
            'password1': 'SecurePass123!@#',
            'password2': 'SecurePass123!@#',
            'accept_terms': True,
        }
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'A user with that email already exists.')

    def test_password_mismatch_rejected(self):
        data = {
            'business_name': 'Mismatch Biz',
            'first_name': 'Alex',
            'last_name': 'Smith',
            'email': 'alex@mismatch.com',
            'password1': 'Password123!@#',
            'password2': 'DifferentPassword456!@#',
            'accept_terms': True,
        }
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Passwords do not match.')

    def test_missing_terms_rejected(self):
        data = {
            'business_name': 'No Terms Biz',
            'first_name': 'Alex',
            'last_name': 'Smith',
            'email': 'alex@noterms.com',
            'password1': 'Password123!@#',
            'password2': 'Password123!@#',
        }
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You must accept the Terms and Conditions')


class EmailVerificationTests(TestCase):
    """
    Tests for secure email verification tokens and views.
    """

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='verify_me@example.com',
            password='TestPassword123!',
            is_email_verified=False,
        )

    def test_email_verification_success(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = email_verification_token.make_token(self.user)
        verify_url = reverse('email_verify', kwargs={'uidb64': uid, 'token': token})

        response = self.client.get(verify_url)
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('email_verify_success'))

        self.user.refresh_from_db()
        self.assertTrue(self.user.is_email_verified)

    def test_invalid_token_fails(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        verify_url = reverse('email_verify', kwargs={'uidb64': uid, 'token': 'invalid-token-123'})

        response = self.client.get(verify_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'authentication/email_verification_failed.html')

        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)


class RoleBasedRoutingTests(TestCase):
    """
    Tests for role-based redirects and dashboard access restrictions.
    """

    def setUp(self):
        self.client = Client()
        self.super_admin = User.objects.create_superuser(
            email='super@platform.com',
            password='SuperPassword123!',
        )
        self.business_admin = User.objects.create_user(
            email='badmin@platform.com',
            password='BizPassword123!',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.team_member = User.objects.create_user(
            email='member@platform.com',
            password='TeamPassword123!',
            role=User.Role.TEAM_MEMBER,
        )

    def test_super_admin_can_access_superadmin_dashboard(self):
        self.client.login(email='super@platform.com', password='SuperPassword123!')
        response = self.client.get(reverse('superadmin_dashboard'))
        self.assertEqual(response.status_code, 200)

    def test_business_admin_cannot_access_superadmin_dashboard(self):
        self.client.login(email='badmin@platform.com', password='BizPassword123!')
        response = self.client.get(reverse('superadmin_dashboard'))
        self.assertEqual(response.status_code, 403)

    def test_team_member_cannot_access_superadmin_dashboard(self):
        self.client.login(email='member@platform.com', password='TeamPassword123!')
        response = self.client.get(reverse('superadmin_dashboard'))
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_user_redirected_to_login(self):
        response = self.client.get(reverse('superadmin_dashboard'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)
