from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact

User = get_user_model()


class ContactTenantIsolationTests(TestCase):
    def setUp(self):
        self.client = Client()

        # Business A
        self.owner_a = User.objects.create_user(
            email='owner_a@example.com',
            password='Password123!',
            first_name='Alice',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_a = Business.objects.create(
            name='Alpha Agency',
            email='alpha@example.com',
            owner=self.owner_a,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz_a,
            user=self.owner_a,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Business B
        self.owner_b = User.objects.create_user(
            email='owner_b@example.com',
            password='Password123!',
            first_name='Bob',
            role=User.Role.BUSINESS_ADMIN,
        )
        self.biz_b = Business.objects.create(
            name='Beta Solutions',
            email='beta@example.com',
            owner=self.owner_b,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            business=self.biz_b,
            user=self.owner_b,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Contacts in A and B
        self.contact_a = Contact.objects.create(
            business=self.biz_a,
            full_name='Customer Alpha',
            email='customer.a@test.com',
            phone_number='+1111111111',
            status=Contact.Status.CUSTOMER,
            source=Contact.Source.WHATSAPP,
            tags='vip, agency',
        )
        self.contact_b = Contact.objects.create(
            business=self.biz_b,
            full_name='Customer Beta',
            email='customer.b@test.com',
            phone_number='+2222222222',
            status=Contact.Status.LEAD,
            source=Contact.Source.INSTAGRAM,
            tags='prospect',
        )

    def login_user(self, user, business):
        self.client.login(email=user.email, password='Password123!')
        session = self.client.session
        session['current_business_id'] = business.id
        session.save()

    def test_contact_list_tenant_isolation(self):
        self.login_user(self.owner_a, self.biz_a)
        response = self.client.get(reverse('contact_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Customer Alpha')
        self.assertNotContains(response, 'Customer Beta')

    def test_contact_detail_tenant_isolation(self):
        self.login_user(self.owner_a, self.biz_a)
        # Attempt to access Contact B belonging to Business B
        response = self.client.get(reverse('contact_detail', kwargs={'pk': self.contact_b.pk}))
        self.assertEqual(response.status_code, 404)

        # Access Contact A belonging to Business A
        response_a = self.client.get(reverse('contact_detail', kwargs={'pk': self.contact_a.pk}))
        self.assertEqual(response_a.status_code, 200)
        self.assertContains(response_a, 'Customer Alpha')

    def test_contact_create(self):
        self.login_user(self.owner_a, self.biz_a)
        data = {
            'full_name': 'New Lead Alice',
            'email': 'new.lead@test.com',
            'phone_number': '+1555123456',
            'source': Contact.Source.FACEBOOK,
            'status': Contact.Status.LEAD,
            'tags': 'new, inbound',
            'notes': 'Met via FB ad campaign',
        }
        response = self.client.post(reverse('contact_create'), data)
        self.assertEqual(response.status_code, 302)

        created = Contact.objects.filter(email='new.lead@test.com').first()
        self.assertIsNotNone(created)
        self.assertEqual(created.business, self.biz_a)
        self.assertEqual(created.full_name, 'New Lead Alice')

    def test_contact_update(self):
        self.login_user(self.owner_a, self.biz_a)
        data = {
            'full_name': 'Customer Alpha Updated',
            'email': 'customer.a@test.com',
            'phone_number': '+1111111111',
            'source': Contact.Source.WHATSAPP,
            'status': Contact.Status.CUSTOMER,
            'tags': 'vip, premium',
            'notes': 'Upgraded lead status',
        }
        response = self.client.post(reverse('contact_update', kwargs={'pk': self.contact_a.pk}), data)
        self.assertEqual(response.status_code, 302)

        self.contact_a.refresh_from_db()
        self.assertEqual(self.contact_a.full_name, 'Customer Alpha Updated')
        self.assertEqual(self.contact_a.status, Contact.Status.CUSTOMER)

    def test_contact_delete(self):
        self.login_user(self.owner_a, self.biz_a)
        response = self.client.post(reverse('contact_delete', kwargs={'pk': self.contact_a.pk}))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Contact.objects.filter(pk=self.contact_a.pk).exists())

    def test_contact_export_csv(self):
        self.login_user(self.owner_a, self.biz_a)
        response = self.client.get(reverse('contact_export_csv'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv')
        content = response.content.decode('utf-8')
        self.assertIn('Customer Alpha', content)
        self.assertNotIn('Customer Beta', content)
