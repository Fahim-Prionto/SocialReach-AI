"""Tests for Follow-up Management in SocialReach AI CRM."""
from datetime import date, timedelta
from django.test import TestCase, Client
from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.crm.models import Customer, Lead, FollowUp
from apps.crm.tasks import send_followup_reminders, mark_missed_followups
from apps.notifications.models import Notification


class FollowUpManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email='fu_owner@test.com', password='Password123!', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Followup Biz', owner=self.owner, status='APPROVED')
        BusinessMembership.objects.create(business=self.biz, user=self.owner, role='BUSINESS_ADMIN', status='ACTIVE')

        self.customer = Customer.objects.create(business=self.biz, full_name='Farhana Begum', phone_number='+8801444444444')
        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['current_business_id'] = self.biz.id
        session.save()

    def test_followup_creation_and_completion(self):
        """Test scheduling a follow-up and marking it completed."""
        fu = FollowUp.objects.create(
            business=self.biz,
            customer=self.customer,
            title='Contract discussion',
            followup_type='CALL',
            scheduled_date=date.today(),
            assigned_to=self.owner,
            status='PENDING',
        )
        resp = self.client.post(f'/business/crm/followups/{fu.pk}/complete/')
        self.assertEqual(resp.status_code, 302)
        fu.refresh_from_db()
        self.assertEqual(fu.status, 'COMPLETED')

    def test_send_followup_reminders_task(self):
        """Test periodic Celery task creates notification and prevents duplicates."""
        fu = FollowUp.objects.create(
            business=self.biz,
            customer=self.customer,
            title='Urgent payment reminder',
            followup_type='WHATSAPP',
            scheduled_date=date.today(),
            assigned_to=self.owner,
            status='PENDING',
            reminder_sent=False,
        )
        res = send_followup_reminders()
        self.assertEqual(res.get('reminders_sent'), 1)

        # Check in-app notification created
        notif = Notification.objects.filter(recipient=self.owner).first()
        self.assertIsNotNone(notif)
        self.assertIn('Follow-up Due', notif.title)

        # Second run should send 0 because reminder_sent is True
        res2 = send_followup_reminders()
        self.assertEqual(res2.get('reminders_sent'), 0)

    def test_mark_missed_followups_task(self):
        """Test periodic Celery task marks overdue pending follow-ups as MISSED."""
        past_date = date.today() - timedelta(days=2)
        fu = FollowUp.objects.create(
            business=self.biz,
            customer=self.customer,
            title='Old meeting that was missed',
            followup_type='MEETING',
            scheduled_date=past_date,
            assigned_to=self.owner,
            status='PENDING',
        )
        res = mark_missed_followups()
        self.assertGreaterEqual(res.get('missed_followups_marked'), 1)
        fu.refresh_from_db()
        self.assertEqual(fu.status, 'MISSED')
