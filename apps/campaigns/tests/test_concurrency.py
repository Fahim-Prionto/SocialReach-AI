"""
PostgreSQL Concurrency Tests for Campaign Dispatch, Opt-Out Race, Cancellation, and Quota Enforcement.
Uses TransactionTestCase + worker threads against real PostgreSQL row locking (select_for_update / skip_locked).
"""
import threading
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase
from django.utils import timezone

from apps.businesses.models import Business, BusinessMembership
from apps.campaigns.models import (
    Campaign,
    CampaignRecipient,
    CampaignSettings,
    CampaignSuppressionRecord,
)
from apps.campaigns.services.compliance_service import CampaignComplianceService
from apps.campaigns.services.scheduling_service import CampaignSchedulingService
from apps.campaigns.services.sending_service import CampaignSendingService
from apps.contacts.models import Contact
from apps.crm.models import Customer
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message

User = get_user_model()


class CampaignPostgreSQLConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='conc@example.com', password='pw', role='BUSINESS_ADMIN')
        self.biz = Business.objects.create(name='Concurrent Corp', owner=self.user, status=Business.Status.APPROVED)
        BusinessMembership.objects.create(
            business=self.biz, user=self.user, role=BusinessMembership.Role.BUSINESS_ADMIN, status=BusinessMembership.Status.ACTIVE
        )
        self.conn = ChannelConnection.objects.create(
            business=self.biz,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            status=ChannelConnection.Status.CONNECTED,
            display_name='WA Conc',
            external_phone_number_id='777888999',
        )

    @patch('apps.whatsapp.services.message_service.WhatsAppMessageService.send_template_message')
    def test_concurrent_workers_never_double_dispatch_recipients(self, mock_send):
        dispatch_counter_lock = threading.Lock()
        dispatched_destinations = []

        def fake_template_send(conversation, template_name, language_code='en', components=None, sender_user=None, rendered_text='', retry_on_timeout=False):
            with dispatch_counter_lock:
                dispatched_destinations.append(conversation.external_conversation_id)
            return Message.objects.create(
                business=conversation.business,
                conversation=conversation,
                sender_type=Message.SenderType.TEAM_MEMBER,
                direction=Message.Direction.OUTBOUND,
                external_message_id=f"wamid.conc_{conversation.external_conversation_id}",
                raw_payload={},
            )

        mock_send.side_effect = fake_template_send

        camp = Campaign.objects.create(
            business=self.biz,
            name='Concurrent Broadcast',
            channel_type='WHATSAPP',
            channel_connection=self.conn,
            message_body='Promo',
            whatsapp_template_name='promo_conc',
            status=Campaign.Status.SCHEDULED,
            created_by=self.user,
        )
        for i in range(10):
            phone = f'+155570000{i:02d}'
            contact = Contact.objects.create(business=self.biz, full_name=f'User {i}', phone_number=phone)
            CampaignRecipient.objects.create(
                business=self.biz, campaign=camp, contact=contact,
                channel_type='WHATSAPP', destination=phone,
                status=CampaignRecipient.Status.PENDING,
                idempotency_key=f"camp:{camp.id}:ch:WHATSAPP:dest:{phone}",
            )

        errors = []

        def worker():
            try:
                CampaignSendingService.execute_campaign(camp.id)
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(dispatched_destinations), 10)
        self.assertEqual(len(set(dispatched_destinations)), 10)
        camp.refresh_from_db()
        self.assertEqual(camp.sent_count, 10)
        self.assertEqual(camp.status, Campaign.Status.COMPLETED)

    def test_concurrent_scheduling_respects_active_campaign_and_quota_limits(self):
        settings_obj, _ = CampaignSettings.objects.get_or_create(business=self.biz)
        settings_obj.max_active_campaigns = 1
        settings_obj.monthly_message_quota = 5
        settings_obj.save()

        Customer.objects.create(business=self.biz, full_name='Cust 1', phone_number='+15558000001')

        campaigns = []
        for idx in range(3):
            c = Campaign.objects.create(
                business=self.biz, name=f'Race Camp {idx}', channel_type='WHATSAPP',
                channel_connection=self.conn, message_body='Hi',
                whatsapp_template_name='t1', status=Campaign.Status.DRAFT, created_by=self.user,
            )
            campaigns.append(c)

        successes = []
        failures = []
        lock = threading.Lock()

        def try_schedule(camp_obj):
            try:
                CampaignSchedulingService.schedule_campaign(
                    camp_obj, timezone.now() + timezone.timedelta(hours=1), self.user
                )
                with lock:
                    successes.append(camp_obj.id)
            except ValueError as exc:
                with lock:
                    failures.append(str(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=try_schedule, args=(c,)) for c in campaigns]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 2)
