"""
Comprehensive test suite for Step 4 — Unified Inbox & WhatsApp Integration.
Tests cover: webhook validation, inbound message processing, deduplication,
status updates, tenant isolation, send message, and API endpoints.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection
from apps.unified_inbox.models import Conversation, Message, MessageStatusEvent, WebhookEvent
from apps.whatsapp.services.message_service import WhatsAppMessageService, _normalize_phone
from apps.whatsapp.services.status_service import WhatsAppStatusService
from apps.whatsapp.services.webhook_service import WhatsAppWebhookService, validate_signature

User = get_user_model()


# ─── Shared Test Data Helpers ────────────────────────────────────────────────

def make_user(email, role='BUSINESS_ADMIN', **kw):
    u = User.objects.create_user(email=email, password='testpass123', role=role, **kw)
    return u


def make_business(name='Test Biz', owner=None):
    b = Business.objects.create(name=name, owner=owner or make_user(f'owner_{name}@test.com'))
    return b


def make_membership(user, business, role='BUSINESS_ADMIN'):
    return BusinessMembership.objects.create(user=user, business=business, role=role)


def make_channel_connection(business, phone_number_id='123456', status='CONNECTED'):
    conn = ChannelConnection(
        business=business,
        channel_type=ChannelConnection.ChannelType.WHATSAPP,
        display_name='Test WA',
        external_phone_number_id=phone_number_id,
        display_phone_number='+1 555 000 0001',
        status=status,
    )
    conn.set_access_token('fake-access-token')
    conn.set_app_secret('fake-app-secret')
    conn.save()
    return conn


def make_webhook_payload(phone_number_id='123456', from_number='15551234567',
                          message_id='wamid.test001', text='Hello'):
    return {
        'object': 'whatsapp_business_account',
        'entry': [{
            'id': 'biz_id',
            'changes': [{
                'field': 'messages',
                'value': {
                    'metadata': {
                        'display_phone_number': '+1 555 000 0001',
                        'phone_number_id': phone_number_id,
                    },
                    'messages': [{
                        'id': message_id,
                        'from': from_number,
                        'timestamp': '1700000000',
                        'type': 'text',
                        'text': {'body': text},
                    }],
                },
            }],
        }],
    }


def make_status_payload(message_id='wamid.test001', status='delivered'):
    return {
        'object': 'whatsapp_business_account',
        'entry': [{
            'id': 'biz_id',
            'changes': [{
                'field': 'messages',
                'value': {
                    'metadata': {'phone_number_id': '123456'},
                    'statuses': [{
                        'id': message_id,
                        'status': status,
                        'timestamp': '1700000100',
                        'recipient_id': '15551234567',
                    }],
                },
            }],
        }],
    }


# ─── 1. Encryption Tests ─────────────────────────────────────────────────────

class EncryptionTests(TestCase):
    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()

    def test_encrypt_decrypt_roundtrip(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            from apps.integrations.encryption import decrypt_credential, encrypt_credential
            secret = 'my-super-secret-token'
            ciphertext = encrypt_credential(secret)
            self.assertNotEqual(ciphertext, secret)
            self.assertEqual(decrypt_credential(ciphertext), secret)

    def test_empty_string(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            from apps.integrations.encryption import decrypt_credential, encrypt_credential
            self.assertEqual(encrypt_credential(''), '')
            self.assertEqual(decrypt_credential(''), '')

    def test_missing_key_raises(self):
        with self.settings(FIELD_ENCRYPTION_KEY=''):
            from importlib import reload
            import apps.integrations.encryption as enc_mod
            reload(enc_mod)
            from django.core.exceptions import ImproperlyConfigured
            with self.assertRaises(ImproperlyConfigured):
                enc_mod.encrypt_credential('test')


# ─── 2. Webhook Signature Validation ─────────────────────────────────────────

class WebhookSignatureTests(TestCase):
    APP_SECRET = 'test-app-secret-abc123'

    def _make_signature(self, body: bytes) -> str:
        digest = hmac.new(
            self.APP_SECRET.encode(), body, hashlib.sha256
        ).hexdigest()
        return f'sha256={digest}'

    def test_valid_signature(self):
        body = b'{"object": "whatsapp_business_account"}'
        sig = self._make_signature(body)
        self.assertTrue(validate_signature(body, sig, self.APP_SECRET))

    def test_invalid_signature(self):
        body = b'{"object": "whatsapp_business_account"}'
        self.assertFalse(validate_signature(body, 'sha256=invalid', self.APP_SECRET))

    def test_missing_signature(self):
        body = b'test'
        self.assertFalse(validate_signature(body, '', self.APP_SECRET))

    def test_missing_app_secret(self):
        body = b'test'
        self.assertFalse(validate_signature(body, 'sha256=anything', ''))

    def test_tampered_body(self):
        original = b'{"object": "whatsapp_business_account"}'
        sig = self._make_signature(original)
        tampered = b'{"object": "whatsapp_business_account", "extra": "injected"}'
        self.assertFalse(validate_signature(tampered, sig, self.APP_SECRET))


# ─── 3. Webhook GET Verification ─────────────────────────────────────────────

class WebhookGetVerificationTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_valid_verification(self):
        with self.settings(META_WEBHOOK_VERIFY_TOKEN='my-verify-token', META_APP_SECRET=''):
            r = self.client.get('/webhooks/whatsapp/', {
                'hub.mode': 'subscribe',
                'hub.verify_token': 'my-verify-token',
                'hub.challenge': 'challenge_string_123',
            })
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.content, b'challenge_string_123')

    def test_invalid_token(self):
        with self.settings(META_WEBHOOK_VERIFY_TOKEN='my-verify-token', META_APP_SECRET=''):
            r = self.client.get('/webhooks/whatsapp/', {
                'hub.mode': 'subscribe',
                'hub.verify_token': 'wrong-token',
                'hub.challenge': 'challenge_string_123',
            })
            self.assertEqual(r.status_code, 403)

    def test_missing_verify_token_setting(self):
        with self.settings(META_WEBHOOK_VERIFY_TOKEN='', META_APP_SECRET=''):
            r = self.client.get('/webhooks/whatsapp/', {
                'hub.mode': 'subscribe',
                'hub.verify_token': '',
                'hub.challenge': 'x',
            })
            self.assertEqual(r.status_code, 403)


# ─── 4. Phone Number Normalization ───────────────────────────────────────────

class PhoneNormalizationTests(TestCase):
    def test_adds_plus_prefix(self):
        self.assertEqual(_normalize_phone('15551234567'), '+15551234567')

    def test_preserves_existing_plus(self):
        self.assertEqual(_normalize_phone('+15551234567'), '+15551234567')

    def test_strips_whitespace(self):
        self.assertEqual(_normalize_phone('  15551234567  '), '+15551234567')


# ─── 5. Inbound Message Processing ───────────────────────────────────────────

class InboundMessageProcessingTests(TestCase):
    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()
        self.business = make_business('InboundBiz')
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn = make_channel_connection(self.business)

    def test_creates_contact_conversation_message(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {
                'id': 'wamid.test_inbound_001',
                'from': '15551234567',
                'timestamp': '1700000000',
                'type': 'text',
                'text': {'body': 'Hi there!'},
            }
            msg = WhatsAppMessageService.process_inbound_message(payload, self.conn)
            self.assertIsNotNone(msg)
            self.assertEqual(msg.text_content, 'Hi there!')
            self.assertEqual(msg.direction, Message.Direction.INBOUND)

            contact = Contact.objects.get(business=self.business, phone_number='+15551234567')
            self.assertEqual(contact.source, Contact.Source.WHATSAPP)

            conv = Conversation.objects.get(business=self.business, contact=contact)
            self.assertEqual(conv.status, Conversation.Status.OPEN)
            self.assertGreater(conv.unread_count, 0)

    def test_duplicate_message_ignored(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {
                'id': 'wamid.dup001',
                'from': '15559999999',
                'timestamp': '1700000000',
                'type': 'text',
                'text': {'body': 'First message'},
            }
            msg1 = WhatsAppMessageService.process_inbound_message(payload, self.conn)
            msg2 = WhatsAppMessageService.process_inbound_message(payload, self.conn)
            self.assertIsNotNone(msg1)
            self.assertIsNone(msg2)
            self.assertEqual(Message.objects.filter(external_message_id='wamid.dup001').count(), 1)

    def test_conversation_deduplication(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            for i, msg_id in enumerate(['wamid.c001', 'wamid.c002', 'wamid.c003']):
                payload = {
                    'id': msg_id,
                    'from': '15558888888',
                    'timestamp': str(1700000000 + i),
                    'type': 'text',
                    'text': {'body': f'Message {i}'},
                }
                WhatsAppMessageService.process_inbound_message(payload, self.conn)

            contact = Contact.objects.get(business=self.business, phone_number='+15558888888')
            self.assertEqual(
                Conversation.objects.filter(business=self.business, contact=contact).count(), 1
            )
            self.assertEqual(
                Message.objects.filter(conversation__contact=contact).count(), 3
            )

    def test_missing_from_field_skipped(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {
                'id': 'wamid.nofrom',
                'timestamp': '1700000000',
                'type': 'text',
                'text': {'body': 'No sender'},
            }
            msg = WhatsAppMessageService.process_inbound_message(payload, self.conn)
            self.assertIsNone(msg)


# ─── 6. Status Update Processing ─────────────────────────────────────────────

class StatusUpdateTests(TestCase):
    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()
        self.business = make_business('StatusBiz')
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn = make_channel_connection(self.business)
        self.contact = Contact.objects.create(
            business=self.business, full_name='Status User', phone_number='+15550001111'
        )
        self.conv = Conversation.objects.create(
            business=self.business, channel_connection=self.conn,
            contact=self.contact, channel_type='WHATSAPP',
        )
        self.msg = Message.objects.create(
            business=self.business, conversation=self.conv,
            external_message_id='wamid.status_test',
            sender_type=Message.SenderType.TEAM_MEMBER,
            direction=Message.Direction.OUTBOUND,
            message_type=Message.MessageType.TEXT,
            text_content='Test outbound',
            delivery_status=Message.DeliveryStatus.SENT,
        )

    def test_delivered_status_update(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {
                'id': 'wamid.status_test',
                'status': 'delivered',
                'timestamp': '1700000100',
                'recipient_id': '15550001111',
            }
            WhatsAppStatusService.process_status_update(payload, self.conn)
            self.msg.refresh_from_db()
            self.assertEqual(self.msg.delivery_status, Message.DeliveryStatus.DELIVERED)
            self.assertIsNotNone(self.msg.delivered_at)
            self.assertEqual(MessageStatusEvent.objects.filter(message=self.msg).count(), 1)

    def test_read_status_update(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {'id': 'wamid.status_test', 'status': 'read', 'timestamp': '1700000200', 'recipient_id': '15550001111'}
            WhatsAppStatusService.process_status_update(payload, self.conn)
            self.msg.refresh_from_db()
            self.assertEqual(self.msg.delivery_status, Message.DeliveryStatus.READ)

    def test_unknown_message_id_skipped(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            payload = {'id': 'wamid.nonexistent', 'status': 'delivered', 'timestamp': '1700000100', 'recipient_id': '15550001111'}
            # Should not raise
            WhatsAppStatusService.process_status_update(payload, self.conn)
            self.assertEqual(MessageStatusEvent.objects.count(), 0)


# ─── 7. Full Webhook POST Flow ────────────────────────────────────────────────

class WebhookPostTests(TestCase):
    APP_SECRET = 'test-secret'

    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()
        self.client = Client()
        self.business = make_business('WebhookBiz')
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn = make_channel_connection(self.business, phone_number_id='WH_PHONE_ID')

    def _post_webhook(self, payload_dict, app_secret=None):
        body = json.dumps(payload_dict).encode()
        secret = app_secret or self.APP_SECRET
        sig = 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            '/webhooks/whatsapp/', data=body, content_type='application/json',
            HTTP_X_HUB_SIGNATURE_256=sig,
        )

    def test_valid_inbound_message(self):
        payload = make_webhook_payload(
            phone_number_id='WH_PHONE_ID',
            from_number='15551110001',
            message_id='wamid.webhook_post_001',
        )
        with self.settings(META_APP_SECRET=self.APP_SECRET, FIELD_ENCRYPTION_KEY=self.key,
                           WEBHOOK_QUEUE_BACKEND='sync'):
            r = self._post_webhook(payload)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(Message.objects.filter(external_message_id='wamid.webhook_post_001').count(), 1)

    def test_invalid_signature_rejected(self):
        payload = make_webhook_payload()
        body = json.dumps(payload).encode()
        with self.settings(META_APP_SECRET=self.APP_SECRET, FIELD_ENCRYPTION_KEY=self.key,
                           WEBHOOK_QUEUE_BACKEND='sync'):
            r = self.client.post(
                '/webhooks/whatsapp/', data=body, content_type='application/json',
                HTTP_X_HUB_SIGNATURE_256='sha256=badhash',
            )
            self.assertEqual(r.status_code, 403)
            self.assertEqual(Message.objects.count(), 0)

    def test_duplicate_webhook_idempotent(self):
        payload = make_webhook_payload(
            phone_number_id='WH_PHONE_ID',
            from_number='15551110002',
            message_id='wamid.dup_webhook',
        )
        with self.settings(META_APP_SECRET=self.APP_SECRET, FIELD_ENCRYPTION_KEY=self.key,
                           WEBHOOK_QUEUE_BACKEND='sync'):
            r1 = self._post_webhook(payload)
            r2 = self._post_webhook(payload)   # same body → same dedup_key
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(Message.objects.filter(external_message_id='wamid.dup_webhook').count(), 1)
            self.assertEqual(WebhookEvent.objects.count(), 1)

    def test_non_whatsapp_object_ignored(self):
        payload = {'object': 'instagram', 'entry': []}
        with self.settings(META_APP_SECRET='', FIELD_ENCRYPTION_KEY=self.key):
            r = self.client.post(
                '/webhooks/whatsapp/', data=json.dumps(payload).encode(),
                content_type='application/json',
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(WebhookEvent.objects.count(), 0)


# ─── 8. Send Message Tests ────────────────────────────────────────────────────

class SendMessageTests(TestCase):
    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()
        self.business = make_business('SendBiz')
        self.user = make_user('agent@sendbiz.com', role='BUSINESS_ADMIN')
        make_membership(self.user, self.business)
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn = make_channel_connection(self.business)
        self.contact = Contact.objects.create(
            business=self.business, full_name='Send Test', phone_number='+15550002222'
        )
        self.conv = Conversation.objects.create(
            business=self.business, channel_connection=self.conn,
            contact=self.contact, channel_type='WHATSAPP',
        )
        # Create a recent inbound message so the 24h window is open
        Message.objects.create(
            business=self.business, conversation=self.conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=self.contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Hi agent', delivery_status=Message.DeliveryStatus.RECEIVED,
        )

    @patch('apps.whatsapp.services.message_service.WhatsAppClient')
    def test_send_text_message_success(self, MockClient):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            mock_instance = MockClient.return_value
            mock_instance.send_text_message.return_value = {
                'messages': [{'id': 'wamid.outbound001'}]
            }
            msg = WhatsAppMessageService.send_text_message(
                conversation=self.conv, text='Hello customer!', sender_user=self.user
            )
            self.assertEqual(msg.delivery_status, Message.DeliveryStatus.SENT)
            self.assertEqual(msg.external_message_id, 'wamid.outbound001')
            self.assertEqual(msg.direction, Message.Direction.OUTBOUND)

    def test_send_fails_no_session_window(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            # Remove the inbound message
            Message.objects.filter(direction=Message.Direction.INBOUND).delete()
            with self.assertRaises(ValueError, msg='24-hour window'):
                WhatsAppMessageService.send_text_message(
                    conversation=self.conv, text='Oops', sender_user=self.user
                )

    def test_send_fails_disconnected_channel(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn.status = ChannelConnection.Status.DISCONNECTED
            self.conn.save()
            with self.assertRaises(ValueError, msg='not active'):
                WhatsAppMessageService.send_text_message(
                    conversation=self.conv, text='Oops', sender_user=self.user
                )


# ─── 9. Tenant Isolation — API Endpoints ─────────────────────────────────────

class TenantIsolationAPITests(TestCase):
    def setUp(self):
        from cryptography.fernet import Fernet
        self.key = Fernet.generate_key().decode()

        self.bizA = make_business('BizA')
        self.bizB = make_business('BizB')
        self.userA = make_user('agentA@test.com')
        self.userB = make_user('agentB@test.com')
        make_membership(self.userA, self.bizA)
        make_membership(self.userB, self.bizB)

        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            connA = make_channel_connection(self.bizA, phone_number_id='PHONE_A')
            connB = make_channel_connection(self.bizB, phone_number_id='PHONE_B')

        contactA = Contact.objects.create(business=self.bizA, full_name='A Customer', phone_number='+15550003333')
        contactB = Contact.objects.create(business=self.bizB, full_name='B Customer', phone_number='+15550004444')
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.convA = Conversation.objects.create(
                business=self.bizA, channel_connection=connA, contact=contactA, channel_type='WHATSAPP')
            self.convB = Conversation.objects.create(
                business=self.bizB, channel_connection=connB, contact=contactB, channel_type='WHATSAPP')

        self.clientA = Client()
        self.clientA.force_login(self.userA)
        self.clientA.session['selected_business_id'] = self.bizA.pk
        session = self.clientA.session
        session['selected_business_id'] = self.bizA.pk
        session.save()

    def test_biz_a_cannot_see_biz_b_conversation(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            r = self.clientA.get(f'/business/inbox/api/conversations/{self.convB.pk}/')
            self.assertEqual(r.status_code, 404)

    def test_biz_a_conversations_only_own(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            r = self.clientA.get('/business/inbox/api/conversations/')
            self.assertEqual(r.status_code, 200)
            ids = [c['id'] for c in r.json()]
            self.assertIn(self.convA.pk, ids)
            self.assertNotIn(self.convB.pk, ids)
