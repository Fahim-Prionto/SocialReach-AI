"""
Comprehensive Test Suite for Step 5 — Social Media Integration Center
(Facebook Pages, Facebook Messenger, and Instagram Professional accounts).
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from cryptography.fernet import Fernet

from apps.businesses.models import Business, BusinessMembership
from apps.contacts.models import Contact
from apps.integrations.models import ChannelConnection, OAuthState
from apps.integrations.permissions import can_manage_integrations
from apps.integrations.services.facebook_oauth_service import FacebookOAuthService
from apps.integrations.services.facebook_page_service import FacebookPageService
from apps.integrations.services.instagram_login_service import InstagramLoginService
from apps.integrations.services.instagram_oauth_service import InstagramOAuthService
from apps.integrations.services.instagram_service import InstagramService
from apps.integrations.services.messenger_service import MessengerService
from apps.integrations.services.meta_base_client import MetaBaseClient
from apps.integrations.services.meta_webhook_service import MetaWebhookService, validate_meta_signature
from apps.integrations.tasks import dispatch_meta_webhook_event, process_meta_webhook_task
from apps.unified_inbox.models import Conversation, Message, WebhookEvent

User = get_user_model()


class IntegrationsBaseTestCase(TestCase):
    """Shared fixtures and helper factories for integration tests."""

    def setUp(self):
        self.key = Fernet.generate_key().decode()
        self.app_secret = 'test-meta-app-secret-123'
        self.app_id = '123456789012345'
        self.verify_token = 'test-verify-token-xyz'

        self.settings_override = self.settings(
            FIELD_ENCRYPTION_KEY=self.key,
            META_APP_SECRET=self.app_secret,
            META_APP_ID=self.app_id,
            META_WEBHOOK_VERIFY_TOKEN=self.verify_token,
            META_GRAPH_API_VERSION='v22.0',
            WEBHOOK_QUEUE_BACKEND='sync',
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        # Create primary business and users
        self.owner = User.objects.create_user(
            email='owner@testbusiness.com',
            password='password123',
            role='BUSINESS_ADMIN',
            first_name='Alice',
            last_name='Owner',
        )
        self.business = Business.objects.create(
            name='Test Business Alpha',
            slug='test-business-alpha',
            owner=self.owner,
            status=Business.Status.APPROVED,
        )
        self.admin_member = BusinessMembership.objects.create(
            user=self.owner,
            business=self.business,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Team member with limited permissions (Support Agent)
        self.support_user = User.objects.create_user(
            email='support@testbusiness.com',
            password='password123',
            role='TEAM_MEMBER',
            first_name='Bob',
            last_name='Support',
        )
        self.support_member = BusinessMembership.objects.create(
            user=self.support_user,
            business=self.business,
            role=BusinessMembership.Role.CUSTOMER_SUPPORT,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Competitor business for tenant isolation testing
        self.other_owner = User.objects.create_user(
            email='other@competitor.com',
            password='password123',
            role='BUSINESS_ADMIN',
            first_name='Eve',
            last_name='Other',
        )
        self.other_business = Business.objects.create(
            name='Competitor Business Beta',
            slug='competitor-business-beta',
            owner=self.other_owner,
            status=Business.Status.APPROVED,
        )
        BusinessMembership.objects.create(
            user=self.other_owner,
            business=self.other_business,
            role=BusinessMembership.Role.BUSINESS_ADMIN,
            status=BusinessMembership.Status.ACTIVE,
        )

        # Authenticated client setup
        self.client = Client()
        self.client.force_login(self.owner)
        session = self.client.session
        session['selected_business_id'] = self.business.pk
        session.save()

    def create_fb_connection(self, page_id='10000001', page_name='Alpha Page', status='CONNECTED'):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            conn = ChannelConnection(
                business=self.business,
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
                display_name=page_name,
                external_account_id=page_id,
                status=status,
            )
            conn.set_access_token('fake-page-access-token-xyz')
            conn.save()
            return conn

    def create_ig_connection(self, account_id='20000001', username='alpha_brand', status='CONNECTED'):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            conn = ChannelConnection(
                business=self.business,
                channel_type=ChannelConnection.ChannelType.INSTAGRAM,
                display_name=f'@{username}',
                external_account_id=account_id,
                status=status,
            )
            conn.set_access_token('fake-ig-access-token-xyz')
            conn.save()
            return conn


# ─── 1. OAUTH STATE & PERMISSION TESTS ───────────────────────────────────────

class OAuthStateAndPermissionTests(IntegrationsBaseTestCase):

    def test_can_manage_integrations_permissions(self):
        # Owner & Business Admin can manage
        self.assertTrue(can_manage_integrations(self.owner, self.business))
        # Support agent cannot manage credentials
        self.assertFalse(can_manage_integrations(self.support_user, self.business))
        # Unrelated user cannot manage
        self.assertFalse(can_manage_integrations(self.other_owner, self.business))

    def test_oauth_state_generation_and_expiration(self):
        state = OAuthState.generate(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.FACEBOOK,
            expires_in_minutes=15,
        )
        self.assertTrue(state.is_valid())
        self.assertFalse(state.is_used)

        # Test expiration
        state.expires_at = timezone.now() - timedelta(minutes=1)
        state.save()
        self.assertFalse(state.is_valid())

    def test_oauth_state_one_time_consumption(self):
        state = OAuthState.generate(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.FACEBOOK,
            expires_in_minutes=15,
        )
        consumed = FacebookOAuthService.validate_callback_state(
            state_token=state.state_token,
            user=self.owner,
            current_business=self.business,
        )
        self.assertEqual(consumed.pk, state.pk)
        self.assertTrue(consumed.is_used)

        # Second attempt must fail
        with self.assertRaises(ValueError):
            FacebookOAuthService.validate_callback_state(
                state_token=state.state_token,
                user=self.owner,
                current_business=self.business,
            )

    def test_oauth_state_cross_user_rejection(self):
        state = OAuthState.generate(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.FACEBOOK,
        )
        # Attempting to validate with a different user must raise ValueError
        with self.assertRaises(ValueError):
            FacebookOAuthService.validate_callback_state(
                state_token=state.state_token,
                user=self.other_owner,
                current_business=self.business,
            )


# ─── 2. FACEBOOK OAUTH & PAGE CONNECTION TESTS ───────────────────────────────

class FacebookIntegrationTests(IntegrationsBaseTestCase):

    def test_facebook_connect_redirects_to_meta(self):
        with self.settings(META_APP_ID=self.app_id):
            response = self.client.get('/business/integrations/facebook/connect/')
            self.assertEqual(response.status_code, 302)
            self.assertIn('facebook.com', response.url)
            self.assertIn(self.app_id, response.url)
            self.assertIn('pages_messaging', response.url)

    def test_support_user_denied_facebook_connect(self):
        self.client.force_login(self.support_user)
        session = self.client.session
        session['selected_business_id'] = self.business.pk
        session.save()

        response = self.client.get('/business/integrations/facebook/connect/')
        self.assertEqual(response.status_code, 403)

    @patch('apps.integrations.services.facebook_page_service.FacebookPageService.subscribe_page_to_webhooks')
    def test_connect_multiple_facebook_pages(self, mock_subscribe):
        mock_subscribe.return_value = (True, "")
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            # Connect Page 1
            p1 = FacebookPageService.connect_page(
                business=self.business,
                page_id='PAGE_101',
                page_name='Marketing Page',
                page_access_token='token-page-101',
                category='Brand',
            )
            # Connect Page 2 under same business
            p2 = FacebookPageService.connect_page(
                business=self.business,
                page_id='PAGE_102',
                page_name='Support Page',
                page_access_token='token-page-102',
                category='Customer Service',
            )
            self.assertEqual(p1.status, ChannelConnection.Status.CONNECTED)
            self.assertEqual(p2.status, ChannelConnection.Status.CONNECTED)
            self.assertEqual(
                ChannelConnection.objects.filter(business=self.business, channel_type='FACEBOOK').count(),
                2,
            )
            # Verify access tokens are stored encrypted and can be retrieved
            self.assertEqual(p1.get_access_token(), 'token-page-101')
            self.assertEqual(p2.get_access_token(), 'token-page-102')

    def test_disconnect_facebook_page_preserves_record(self):
        conn = self.create_fb_connection(page_id='PAGE_DISC', page_name='Disc Page')
        self.assertEqual(conn.status, ChannelConnection.Status.CONNECTED)

        FacebookPageService.disconnect_page(conn)
        conn.refresh_from_db()
        self.assertEqual(conn.status, ChannelConnection.Status.DISCONNECTED)
        # Ensure connection record still exists (not deleted from DB)
        self.assertTrue(ChannelConnection.objects.filter(pk=conn.pk).exists())


# ─── 3. MESSENGER INBOUND & OUTBOUND MESSAGING TESTS ─────────────────────────

class MessengerMessagingTests(IntegrationsBaseTestCase):

    def setUp(self):
        super().setUp()
        self.conn = self.create_fb_connection(page_id='PAGE_MSG_TEST', page_name='Messenger Test Page')

    def test_inbound_messenger_message_creates_contact_and_conversation(self):
        event = {
            'sender': {'id': 'PSID_9999'},
            'recipient': {'id': 'PAGE_MSG_TEST'},
            'timestamp': 1700000000,
            'message': {
                'mid': 'mid.fb_inbound_001',
                'text': 'Hello from Facebook Messenger!',
            },
        }
        msg = MessengerService.process_inbound_messaging_event(event, page_id='PAGE_MSG_TEST')
        self.assertIsNotNone(msg)
        self.assertEqual(msg.text_content, 'Hello from Facebook Messenger!')
        self.assertEqual(msg.direction, Message.Direction.INBOUND)
        self.assertEqual(msg.delivery_status, Message.DeliveryStatus.RECEIVED)

        # Verify contact created with source FACEBOOK
        contact = Contact.objects.get(business=self.business, source=Contact.Source.FACEBOOK)
        self.assertIn('PSID_9999', contact.notes)

        # Verify conversation created
        conv = Conversation.objects.get(business=self.business, contact=contact)
        self.assertEqual(conv.channel_type, ChannelConnection.ChannelType.FACEBOOK)
        self.assertEqual(conv.channel_connection, self.conn)
        self.assertEqual(conv.status, Conversation.Status.OPEN)
        self.assertGreater(conv.unread_count, 0)

    def test_inbound_messenger_deduplication(self):
        event = {
            'sender': {'id': 'PSID_8888'},
            'recipient': {'id': 'PAGE_MSG_TEST'},
            'timestamp': 1700000000,
            'message': {
                'mid': 'mid.fb_dup_001',
                'text': 'First delivery',
            },
        }
        msg1 = MessengerService.process_inbound_messaging_event(event, page_id='PAGE_MSG_TEST')
        msg2 = MessengerService.process_inbound_messaging_event(event, page_id='PAGE_MSG_TEST')
        self.assertIsNotNone(msg1)
        self.assertIsNone(msg2)
        self.assertEqual(Message.objects.filter(external_message_id='mid.fb_dup_001').count(), 1)

    @patch('apps.integrations.services.meta_base_client.MetaBaseClient.request')
    def test_outbound_messenger_message_success(self, mock_request):
        mock_request.return_value = {'message_id': 'mid.fb_outbound_resp_001'}
        contact = Contact.objects.create(
            business=self.business,
            full_name='Customer John',
            source=Contact.Source.FACEBOOK,
            notes='psid:PSID_7777',
        )
        conv = Conversation.objects.create(
            business=self.business,
            channel_connection=self.conn,
            contact=contact,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
        )
        # Create recent inbound message to open 24h window
        Message.objects.create(
            business=self.business,
            conversation=conv,
            direction=Message.Direction.INBOUND,
            message_type=Message.MessageType.TEXT,
            text_content='Inbound question',
            delivery_status=Message.DeliveryStatus.RECEIVED,
        )

        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            out_msg = MessengerService.send_text_message(conv, 'Replying from Inbox', self.owner)
            self.assertEqual(out_msg.delivery_status, Message.DeliveryStatus.SENT)
            self.assertEqual(out_msg.external_message_id, 'mid.fb_outbound_resp_001')
            self.assertEqual(out_msg.direction, Message.Direction.OUTBOUND)

    def test_outbound_messenger_fails_outside_24h_window(self):
        contact = Contact.objects.create(
            business=self.business,
            full_name='Old Customer',
            source=Contact.Source.FACEBOOK,
            notes='psid:PSID_6666',
        )
        conv = Conversation.objects.create(
            business=self.business,
            channel_connection=self.conn,
            contact=contact,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
        )
        # No inbound messages within 24 hours
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            with self.assertRaises(ValueError, msg='24 hours'):
                MessengerService.send_text_message(conv, 'Attempt reply', self.owner)


# ─── 4. INSTAGRAM OAUTH & MESSAGING TESTS ────────────────────────────────────

class InstagramIntegrationTests(IntegrationsBaseTestCase):

    def test_instagram_connect_redirects_to_meta(self):
        with self.settings(META_APP_ID=self.app_id):
            response = self.client.get('/business/integrations/instagram/connect/')
            self.assertEqual(response.status_code, 302)
            self.assertIn('instagram.com', response.url)
            self.assertIn(self.app_id, response.url)
            self.assertIn('instagram_business_manage_messages', response.url)

    def test_connect_instagram_account(self):
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            ig_conn = InstagramService.connect_account(
                business=self.business,
                account_id='IG_ACCT_9001',
                username='fashion_hub',
                access_token='token-ig-secret-xyz',
                account_type='BUSINESS',
            )
            self.assertEqual(ig_conn.status, ChannelConnection.Status.CONNECTED)
            self.assertEqual(ig_conn.display_name, '@fashion_hub')
            self.assertEqual(ig_conn.get_access_token(), 'token-ig-secret-xyz')

    def test_inbound_instagram_direct_message(self):
        ig_conn = self.create_ig_connection(account_id='IG_INBOUND_TEST', username='mybrand')
        event = {
            'sender': {'id': 'IGSID_1111'},
            'recipient': {'id': 'IG_INBOUND_TEST'},
            'timestamp': 1700000000,
            'message': {
                'mid': 'mid.ig_inbound_001',
                'text': 'How much is this item?',
            },
        }
        msg = InstagramService.process_inbound_messaging_event(event, instagram_account_id='IG_INBOUND_TEST')
        self.assertIsNotNone(msg)
        self.assertEqual(msg.text_content, 'How much is this item?')
        self.assertEqual(msg.direction, Message.Direction.INBOUND)

        contact = Contact.objects.get(business=self.business, source=Contact.Source.INSTAGRAM)
        self.assertIn('IGSID_1111', contact.notes)

        conv = Conversation.objects.get(business=self.business, contact=contact)
        self.assertEqual(conv.channel_type, ChannelConnection.ChannelType.INSTAGRAM)
        self.assertEqual(conv.channel_connection, ig_conn)


# ─── 5. UNIFIED META WEBHOOK TESTS ───────────────────────────────────────────

class MetaWebhookTests(IntegrationsBaseTestCase):

    def _generate_signature(self, body: bytes) -> str:
        digest = hmac.new(self.app_secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    def test_meta_webhook_get_verification_success(self):
        with self.settings(META_WEBHOOK_VERIFY_TOKEN=self.verify_token):
            response = self.client.get('/webhooks/meta/', {
                'hub.mode': 'subscribe',
                'hub.verify_token': self.verify_token,
                'hub.challenge': 'challenge_code_987',
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, b'challenge_code_987')

    def test_meta_webhook_get_verification_invalid_token(self):
        with self.settings(META_WEBHOOK_VERIFY_TOKEN=self.verify_token):
            response = self.client.get('/webhooks/meta/', {
                'hub.mode': 'subscribe',
                'hub.verify_token': 'wrong-token',
                'hub.challenge': 'challenge_code_987',
            })
            self.assertEqual(response.status_code, 403)

    def test_meta_webhook_post_signature_validation(self):
        body = b'{"object":"page","entry":[]}'
        valid_sig = self._generate_signature(body)
        invalid_sig = "sha256=invalidhexcode"

        with self.settings(META_APP_SECRET=self.app_secret):
            # Valid signature returns 200
            res1 = self.client.post('/webhooks/meta/', data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=valid_sig)
            self.assertEqual(res1.status_code, 200)

            # Invalid signature rejected with 403
            res2 = self.client.post('/webhooks/meta/', data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=invalid_sig)
            self.assertEqual(res2.status_code, 403)

    def test_meta_webhook_post_idempotent_deduplication(self):
        body = json.dumps({'object': 'page', 'entry': [{'id': 'P1', 'messaging': []}]}).encode()
        sig = self._generate_signature(body)

        with self.settings(META_APP_SECRET=self.app_secret):
            r1 = self.client.post('/webhooks/meta/', data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
            r2 = self.client.post('/webhooks/meta/', data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            # Only 1 WebhookEvent record created
            self.assertEqual(WebhookEvent.objects.filter(provider='meta').count(), 1)


# ─── 6. SECURITY & TENANT ISOLATION TESTS ────────────────────────────────────

class TenantIsolationAndSecurityTests(IntegrationsBaseTestCase):

    def setUp(self):
        super().setUp()
        self.conn_alpha = self.create_fb_connection(page_id='PAGE_ALPHA', page_name='Alpha Page')
        # Create connection for competitor
        with self.settings(FIELD_ENCRYPTION_KEY=self.key):
            self.conn_beta = ChannelConnection.objects.create(
                business=self.other_business,
                channel_type=ChannelConnection.ChannelType.FACEBOOK,
                display_name='Beta Page',
                external_account_id='PAGE_BETA',
                status=ChannelConnection.Status.CONNECTED,
            )
            self.conn_beta.set_access_token('secret-beta-token')
            self.conn_beta.save()

    def test_business_a_cannot_see_business_b_connections(self):
        # Client logged in as Alpha Owner
        response = self.client.get('/business/integrations/accounts/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Alpha Page')
        self.assertNotContains(response, 'Beta Page')

    def test_business_a_cannot_disconnect_business_b_connection(self):
        # Alpha Owner attempting to disconnect Beta's connection
        response = self.client.post(f'/business/integrations/facebook/{self.conn_beta.pk}/disconnect/')
        self.assertEqual(response.status_code, 404)
        self.conn_beta.refresh_from_db()
        self.assertEqual(self.conn_beta.status, ChannelConnection.Status.CONNECTED)

    def test_tokens_never_exposed_in_html_or_templates(self):
        response = self.client.get('/business/integrations/accounts/')
        self.assertEqual(response.status_code, 200)
        # Verify access token string is never rendered
        self.assertNotContains(response, 'fake-page-access-token-xyz')
        self.assertNotContains(response, 'secret-beta-token')
        self.assertNotContains(response, 'access_token_encrypted')


# ─── 7. UI VIEWS & DASHBOARD VISIBILITY TESTS ────────────────────────────────

class IntegrationViewsTests(IntegrationsBaseTestCase):

    def test_integrations_center_view_loads(self):
        response = self.client.get('/business/integrations/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Social Media Integrations Center')
        self.assertContains(response, 'Facebook Pages')
        self.assertContains(response, 'Instagram')
        self.assertContains(response, 'WhatsApp Business')

    def test_connected_accounts_view_with_filters(self):
        self.create_fb_connection(page_id='PAGE_F1', page_name='Filter Page FB')
        self.create_ig_connection(account_id='IG_F1', username='filter_ig')

        # Filter: Facebook only
        res_fb = self.client.get('/business/integrations/accounts/?platform=FACEBOOK')
        self.assertEqual(res_fb.status_code, 200)
        self.assertContains(res_fb, 'Filter Page FB')
        self.assertNotContains(res_fb, '@filter_ig')

        # Filter: Instagram only
        res_ig = self.client.get('/business/integrations/accounts/?platform=INSTAGRAM')
        self.assertEqual(res_ig.status_code, 200)
        self.assertContains(res_ig, '@filter_ig')
        self.assertNotContains(res_ig, 'Filter Page FB')

    def test_superadmin_dashboard_shows_integration_metrics(self):
        # Create Super Admin
        super_admin = User.objects.create_superuser(
            email='superadmin@socialreach.ai',
            password='superpassword123',
            role='SUPER_ADMIN',
        )
        self.client.force_login(super_admin)
        self.create_fb_connection(page_id='PAGE_SA_1', page_name='SA Page')

        response = self.client.get(reverse('superadmin_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Social Media & Messaging Platform Status')
        self.assertContains(response, 'Facebook Pages')
        self.assertContains(response, 'WhatsApp Lines')


# ─── STEP 5.1 TESTS ──────────────────────────────────────────────────────────

class MetaApiVersionConfigurationTests(IntegrationsBaseTestCase):
    """Verifies centralized and configurable Meta Graph API version and host selection."""

    def test_default_version_is_v22_or_configured(self):
        client = MetaBaseClient()
        self.assertEqual(client.api_version, 'v22.0')
        self.assertTrue(client.base_url.endswith('/v22.0'))

    def test_dynamic_api_version_override(self):
        with self.settings(META_GRAPH_API_VERSION='v21.0'):
            client = MetaBaseClient()
            self.assertEqual(client.api_version, 'v21.0')
            self.assertEqual(client.base_url, 'https://graph.facebook.com/v21.0')

    def test_host_selection_facebook_vs_instagram(self):
        fb_client = MetaBaseClient(base_host='https://graph.facebook.com')
        self.assertEqual(fb_client.base_url, 'https://graph.facebook.com/v22.0')

        ig_client = MetaBaseClient(base_host='https://graph.instagram.com')
        self.assertEqual(ig_client.base_url, 'https://graph.instagram.com/v22.0')


class InstagramLoginServiceTests(IntegrationsBaseTestCase):
    """Tests official Instagram API with Instagram Login authorization flow."""

    def test_get_authorization_url_generates_secure_state_and_scopes(self):
        req = MagicMock()
        req.build_absolute_uri.return_value = 'https://app.socialreach.ai/business/integrations/instagram/login/callback/'

        auth_url = InstagramLoginService.get_authorization_url(
            request=req,
            business=self.business,
            user=self.owner,
        )

        self.assertTrue(auth_url.startswith('https://api.instagram.com/oauth/authorize'))
        self.assertIn(f"client_id={self.app_id}", auth_url)
        self.assertIn("scope=instagram_business_basic%2Cinstagram_business_manage_messages", auth_url)

        # Ensure OAuthState record was created
        state_record = OAuthState.objects.filter(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.INSTAGRAM_LOGIN,
        ).first()
        self.assertIsNotNone(state_record)
        self.assertIn(f"state={state_record.state_token}", auth_url)

    def test_validate_callback_state_single_use(self):
        state = OAuthState.generate(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.INSTAGRAM_LOGIN,
            expires_in_minutes=15,
        )
        validated = InstagramLoginService.validate_callback_state(
            state_token=state.state_token,
            user=self.owner,
            current_business=self.business,
        )
        self.assertEqual(validated.pk, state.pk)

        # Single-use: Second attempt must fail
        with self.assertRaises(ValueError):
            InstagramLoginService.validate_callback_state(
                state_token=state.state_token,
                user=self.owner,
                current_business=self.business,
            )

    @patch('requests.request')
    def test_exchange_code_for_token_and_long_lived_upgrade(self, mock_req):
        # Mock step 1: short-lived token
        mock_short_resp = MagicMock()
        mock_short_resp.ok = True
        mock_short_resp.status_code = 200
        mock_short_resp.json.return_value = {
            'access_token': 'IG_SHORT_TOKEN_123',
            'user_id': '1784140001',
        }

        # Mock step 2: long-lived token
        mock_long_resp = MagicMock()
        mock_long_resp.ok = True
        mock_long_resp.status_code = 200
        mock_long_resp.json.return_value = {
            'access_token': 'IG_LONG_TOKEN_XYZ',
            'token_type': 'bearer',
            'expires_in': 5184000,
        }
        mock_req.side_effect = [mock_short_resp, mock_long_resp]

        result = InstagramLoginService.exchange_code_for_token(
            code='test_ig_code#_',
            redirect_uri='https://app.socialreach.ai/callback/',
        )
        self.assertEqual(result['access_token'], 'IG_LONG_TOKEN_XYZ')
        self.assertEqual(result['user_id'], '1784140001')
        self.assertEqual(result['token_type'], 'user_token')

    def test_connect_account_persists_instagram_login_metadata(self):
        conn = InstagramLoginService.connect_account(
            business=self.business,
            account_id='1784140999',
            username='my_direct_brand',
            access_token='PLAINTEXT_IG_TOKEN',
            account_type='BUSINESS',
        )
        self.assertEqual(conn.status, ChannelConnection.Status.CONNECTED)
        self.assertEqual(conn.auth_method, 'INSTAGRAM_LOGIN')
        self.assertEqual(conn.api_host, 'https://graph.instagram.com')
        self.assertTrue(conn.is_instagram_login)
        self.assertEqual(conn.get_access_token(), 'PLAINTEXT_IG_TOKEN')

    def test_multiple_instagram_accounts_supported(self):
        conn1 = InstagramLoginService.connect_account(
            business=self.business,
            account_id='1784140001',
            username='brand_account_one',
            access_token='TOKEN_ONE',
        )
        conn2 = InstagramLoginService.connect_account(
            business=self.business,
            account_id='1784140002',
            username='brand_account_two',
            access_token='TOKEN_TWO',
        )
        self.assertNotEqual(conn1.pk, conn2.pk)
        self.assertEqual(
            ChannelConnection.objects.filter(
                business=self.business,
                channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            ).count(),
            2,
        )


class MessengerMessagingWindowComplianceTests(IntegrationsBaseTestCase):
    """Tests Meta messaging window compliance for organic chats and Click-to-Messenger ad referrals."""

    def setUp(self):
        super().setUp()
        self.fb_conn = self.create_fb_connection(page_id='PAGE_WIN_1', page_name='Window FB Page')
        self.contact = Contact.objects.create(
            business=self.business,
            full_name='Window Customer',
            source=Contact.Source.FACEBOOK,
            notes='psid:USER_PSID_WIN',
        )
        self.conversation = Conversation.objects.create(
            business=self.business,
            channel_connection=self.fb_conn,
            contact=self.contact,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
        )

    def test_eligibility_false_when_no_inbound_messages(self):
        eligible, reason, win_type, expires = MessengerService.check_messaging_eligibility(self.conversation)
        self.assertFalse(eligible)
        self.assertEqual(win_type, 'NONE')
        self.assertIn("no customer message has been received", reason)

    def test_eligibility_true_within_standard_24_hours(self):
        # Create inbound message received 2 hours ago
        msg = Message.objects.create(
            business=self.business,
            conversation=self.conversation,
            sender_type=Message.SenderType.CONTACT,
            direction=Message.Direction.INBOUND,
            text_content='Hello Page!',
        )
        eligible, reason, win_type, expires = MessengerService.check_messaging_eligibility(self.conversation)
        self.assertTrue(eligible)
        self.assertEqual(win_type, 'STANDARD_24H')
        self.assertIn("Active standard 24-hour", reason)

    def test_eligibility_false_when_standard_24_hours_expired(self):
        # Create inbound message received 26 hours ago
        old_time = timezone.now() - timedelta(hours=26)
        msg = Message.objects.create(
            business=self.business,
            conversation=self.conversation,
            sender_type=Message.SenderType.CONTACT,
            direction=Message.Direction.INBOUND,
            text_content='Old message',
        )
        Message.objects.filter(pk=msg.pk).update(created_at=old_time)

        eligible, reason, win_type, expires = MessengerService.check_messaging_eligibility(self.conversation)
        self.assertFalse(eligible)
        self.assertEqual(win_type, 'EXPIRED')
        self.assertIn("standard 24-hour window expired", reason)
        self.assertIn("Human Agent or Message Tags", reason)

    def test_eligibility_true_with_click_to_messenger_ad_referral(self):
        # Customer entered via Click-to-Messenger ad 30 hours ago (outside 24h, inside 7-day referral window)
        msg_time = timezone.now() - timedelta(hours=30)
        msg = Message.objects.create(
            business=self.business,
            conversation=self.conversation,
            sender_type=Message.SenderType.CONTACT,
            direction=Message.Direction.INBOUND,
            text_content='I saw your ad!',
        )
        Message.objects.filter(pk=msg.pk).update(created_at=msg_time)

        # Set ad referral metadata on conversation
        self.conversation.metadata = {
            'referral': {
                'source': 'ADS',
                'is_ad_referral': True,
                'ad_id': '987654321',
                'ad_title': 'Special Summer Sale',
                'window_hours': 168,  # 7 days
            }
        }
        self.conversation.save()

        eligible, reason, win_type, expires = MessengerService.check_messaging_eligibility(self.conversation)
        self.assertTrue(eligible)
        self.assertEqual(win_type, 'AD_REFERRAL_EXTENDED')
        self.assertIn("Active Click-to-Messenger ad referral window", reason)
        self.assertIn("Special Summer Sale", reason)

    def test_inbound_webhook_event_captures_ad_referral_metadata(self):
        event = {
            'sender': {'id': 'PSID_AD_USER_1'},
            'recipient': {'id': 'PAGE_WIN_1'},
            'message': {
                'mid': 'mid.ad.inbound.1',
                'text': 'Hi, saw your ad',
                'referral': {
                    'source': 'ADS',
                    'ad_id': 'AD_112233',
                    'ads_context_data': {
                        'ad_title': 'Promo Fall 2026',
                    },
                },
            },
        }
        msg = MessengerService.process_inbound_messaging_event(event, page_id='PAGE_WIN_1')
        self.assertIsNotNone(msg)
        conv = msg.conversation
        self.assertIn('referral', conv.metadata)
        self.assertTrue(conv.metadata['referral']['is_ad_referral'])
        self.assertEqual(conv.metadata['referral']['ad_id'], 'AD_112233')
        self.assertEqual(conv.metadata['referral']['ad_title'], 'Promo Fall 2026')


class WebhookQueueAndCeleryHardeningTests(IntegrationsBaseTestCase):
    """Tests production webhook queue persistence, acknowledgment, retries, and dead-letter handling."""

    def test_immediate_durable_persistence(self):
        raw_body = json.dumps({'object': 'page', 'entry': []}).encode('utf-8')
        sig = 'sha256=' + hmac.new(self.app_secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()

        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            response = self.client.post(
                reverse('meta_webhook'),
                data=raw_body,
                content_type='application/json',
                HTTP_X_HUB_SIGNATURE_256=sig,
            )
            self.assertEqual(response.status_code, 200)

        # Durable record exists in database
        event = WebhookEvent.objects.filter(provider='meta').first()
        self.assertIsNotNone(event)

    def test_duplicate_webhook_payload_deduplication(self):
        raw_body = json.dumps({'object': 'page', 'entry': [{'id': 'P_DEDUP_1'}]}).encode('utf-8')
        sig = 'sha256=' + hmac.new(self.app_secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()

        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            # First delivery
            res1 = self.client.post(reverse('meta_webhook'), data=raw_body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
            self.assertEqual(res1.status_code, 200)

            # Duplicate delivery
            res2 = self.client.post(reverse('meta_webhook'), data=raw_body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
            self.assertEqual(res2.status_code, 200)

        # Exactly 1 record created
        self.assertEqual(WebhookEvent.objects.filter(provider='meta').count(), 1)

    def test_worker_restart_recovery_via_management_command(self):
        from django.core.management import call_command

        # Create stalled PROCESSING event received 15 mins ago
        stalled_time = timezone.now() - timedelta(minutes=15)
        event = WebhookEvent.objects.create(
            provider='meta',
            payload={'object': 'page', 'entry': []},
            processing_status=WebhookEvent.Status.PROCESSING,
        )
        WebhookEvent.objects.filter(pk=event.pk).update(received_at=stalled_time)

        # Call recovery command: resets to RECEIVED and immediately processes it
        call_command('process_meta_webhook_queue', retry_stalled=True)

        event.refresh_from_db()
        self.assertEqual(event.processing_status, WebhookEvent.Status.PROCESSED)


class InstagramLoginViewsTests(IntegrationsBaseTestCase):
    """Tests web views for Instagram Login flow."""

    def test_instagram_login_connect_redirects_to_instagram_authorize(self):
        response = self.client.get(reverse('instagram_login_connect'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('https://api.instagram.com/oauth/authorize'))
        self.assertIn('instagram_business_basic', response.url)

    def test_instagram_connect_with_method_param(self):
        # ?method=instagram_login redirects to instagram_login_connect
        response = self.client.get(reverse('instagram_connect') + '?method=instagram_login')
        self.assertRedirects(response, reverse('instagram_login_connect'), fetch_redirect_response=False)

    @patch('apps.integrations.services.instagram_login_service.InstagramLoginService.exchange_code_for_token')
    @patch('apps.integrations.services.instagram_login_service.InstagramLoginService.get_account_details')
    def test_instagram_login_callback_success(self, mock_details, mock_exchange):
        state = OAuthState.generate(
            business=self.business,
            user=self.owner,
            provider=OAuthState.Provider.INSTAGRAM_LOGIN,
            expires_in_minutes=15,
        )
        mock_exchange.return_value = {
            'access_token': 'IG_LONG_LIVE_TOKEN_ABC',
            'user_id': '17841455555',
            'token_type': 'user_token',
        }
        mock_details.return_value = {
            'id': '17841455555',
            'username': 'direct_ig_biz',
            'account_type': 'BUSINESS',
        }

        response = self.client.get(
            reverse('instagram_login_callback'),
            {'code': 'test_code_xyz', 'state': state.state_token},
        )
        self.assertRedirects(response, reverse('connected_accounts'))

        conn = ChannelConnection.objects.filter(
            business=self.business,
            external_account_id='17841455555',
        ).first()
        self.assertIsNotNone(conn)
        self.assertEqual(conn.auth_method, 'INSTAGRAM_LOGIN')
        self.assertEqual(conn.display_name, '@direct_ig_biz')


# ═══════════════════════════════════════════════════════════════════════════════
# STEP 5.2 — Meta Integration Verification & Production Readiness Audit Tests
# ═══════════════════════════════════════════════════════════════════════════════


class WhatsAppClientVersionTests(IntegrationsBaseTestCase):
    """
    Verify WhatsAppClient uses META_GRAPH_API_VERSION, not a hardcoded fallback.
    Previously the fallback was 'v20.0'; it must now be 'v22.0'.
    """

    def test_whatsapp_client_default_version_is_v22(self):
        from apps.whatsapp.services.client import WhatsAppClient
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = WhatsAppClient(access_token='tok', phone_number_id='123')
            self.assertEqual(client.api_version, 'v22.0')

    def test_whatsapp_client_respects_configured_version(self):
        from apps.whatsapp.services.client import WhatsAppClient
        with self.settings(META_GRAPH_API_VERSION='v23.0'):
            client = WhatsAppClient(access_token='tok', phone_number_id='123')
            self.assertEqual(client.api_version, 'v23.0')

    def test_whatsapp_client_explicit_version_overrides_setting(self):
        """Explicit api_version parameter always wins over setting."""
        from apps.whatsapp.services.client import WhatsAppClient
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = WhatsAppClient(access_token='tok', phone_number_id='123', api_version='v21.0')
            self.assertEqual(client.api_version, 'v21.0')

    def test_whatsapp_client_base_url_contains_version(self):
        from apps.whatsapp.services.client import WhatsAppClient
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = WhatsAppClient(access_token='tok', phone_number_id='123')
            self.assertIn('v22.0', client._base_url)
            self.assertIn('graph.facebook.com', client._base_url)


class MetaBaseClientVersionTests(IntegrationsBaseTestCase):
    """
    Verify MetaBaseClient uses META_GRAPH_API_VERSION for all Meta API requests.
    """

    def test_meta_base_client_default_version_is_v22(self):
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = MetaBaseClient(access_token='tok')
            self.assertEqual(client.api_version, 'v22.0')

    def test_meta_base_client_base_url_format(self):
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = MetaBaseClient(access_token='tok')
            self.assertEqual(client.base_url, 'https://graph.facebook.com/v22.0')

    def test_meta_base_client_instagram_host_routing(self):
        """Instagram Login connections use graph.instagram.com."""
        from apps.integrations.services.meta_base_client import INSTAGRAM_GRAPH_BASE
        with self.settings(META_GRAPH_API_VERSION='v22.0'):
            client = MetaBaseClient(access_token='tok', base_host=INSTAGRAM_GRAPH_BASE)
            self.assertIn('graph.instagram.com', client.base_url)
            self.assertNotIn('graph.facebook.com', client.base_url)

    def test_meta_base_client_version_dynamic_override(self):
        with self.settings(META_GRAPH_API_VERSION='v25.0'):
            client = MetaBaseClient()
            self.assertEqual(client.api_version, 'v25.0')
            self.assertIn('v25.0', client.base_url)


class InstagramTokenHostSeparationTests(IntegrationsBaseTestCase):
    """
    Verify Instagram Login tokens never mix with Facebook Page tokens.
    Verify correct API hosts are used for each auth method.
    """

    def _make_ig_connection(self, auth_method='FACEBOOK_LOGIN'):
        conn = ChannelConnection(
            business=self.business,
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
            display_name='Test IG',
            external_account_id='IG_ACCT_001',
            status=ChannelConnection.Status.CONNECTED,
            metadata={'auth_method': auth_method, 'api_host': 'graph.instagram.com' if auth_method == 'INSTAGRAM_LOGIN' else 'graph.facebook.com'},
        )
        conn.set_access_token('test-token-ig')
        conn.save()
        return conn

    def test_facebook_login_connection_uses_facebook_host(self):
        conn = self._make_ig_connection('FACEBOOK_LOGIN')
        self.assertEqual(conn.api_host, 'https://graph.facebook.com')
        self.assertFalse(conn.is_instagram_login)

    def test_instagram_login_connection_uses_instagram_host(self):
        conn = self._make_ig_connection('INSTAGRAM_LOGIN')
        self.assertEqual(conn.api_host, 'https://graph.instagram.com')
        self.assertTrue(conn.is_instagram_login)

    def test_host_separation_in_send_message(self):
        """
        send_text_message routes Instagram Login connections to graph.instagram.com.
        """
        from apps.unified_inbox.models import Conversation, Message
        from apps.contacts.models import Contact

        ig_conn = self._make_ig_connection('INSTAGRAM_LOGIN')
        contact = Contact.objects.create(
            business=self.business,
            full_name='IG User',
            source=Contact.Source.INSTAGRAM,
            status=Contact.Status.NEW,
            notes='Instagram Direct Message Contact\nigsid:999888777',
        )
        conv = Conversation.objects.create(
            business=self.business,
            channel_connection=ig_conn,
            contact=contact,
            channel_type=ChannelConnection.ChannelType.INSTAGRAM,
        )
        Message.objects.create(
            business=self.business, conversation=conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Hi', delivery_status=Message.DeliveryStatus.RECEIVED,
        )

        with patch('apps.integrations.services.instagram_service.MetaBaseClient') as MockClient:
            mock_instance = MagicMock()
            mock_instance.request.return_value = {'message_id': 'ig_mid_001'}
            MockClient.return_value = mock_instance
            InstagramService.send_text_message(conv, 'Hello back!', self.owner)
            call_kwargs = MockClient.call_args
            passed_host = (call_kwargs.kwargs.get('base_host') or
                           (call_kwargs[1].get('base_host') if call_kwargs[1] else None))
            self.assertEqual(passed_host, 'https://graph.instagram.com')

    def test_disconnect_instagram_does_not_remove_conversations(self):
        from apps.unified_inbox.models import Conversation
        from apps.contacts.models import Contact

        ig_conn = self._make_ig_connection('INSTAGRAM_LOGIN')
        contact = Contact.objects.create(
            business=self.business, full_name='IG Disconnect Test',
            source=Contact.Source.INSTAGRAM, status=Contact.Status.NEW,
        )
        conv = Conversation.objects.create(
            business=self.business, channel_connection=ig_conn,
            contact=contact, channel_type=ChannelConnection.ChannelType.INSTAGRAM,
        )
        InstagramService.disconnect_account(ig_conn)
        ig_conn.refresh_from_db()
        self.assertEqual(ig_conn.status, ChannelConnection.Status.DISCONNECTED)
        self.assertTrue(Conversation.objects.filter(pk=conv.pk).exists())
        self.assertTrue(Contact.objects.filter(pk=contact.pk).exists())


class WebhookSignatureSecurityTests(IntegrationsBaseTestCase):
    """
    Verify HMAC-SHA256 webhook signature validation for Meta and WhatsApp endpoints.
    """

    def _make_sig(self, body: bytes, secret: str) -> str:
        import hashlib
        return 'sha256=' + hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()

    def test_meta_webhook_valid_signature_accepted(self):
        body = b'{"object":"page","entry":[]}'
        sig = self._make_sig(body, self.app_secret)
        from apps.integrations.services.meta_webhook_service import validate_meta_signature
        self.assertTrue(validate_meta_signature(body, sig, self.app_secret))

    def test_meta_webhook_tampered_body_rejected(self):
        original = b'{"object":"page","entry":[]}'
        sig = self._make_sig(original, self.app_secret)
        tampered = b'{"object":"page","entry":[],"injected":"true"}'
        from apps.integrations.services.meta_webhook_service import validate_meta_signature
        self.assertFalse(validate_meta_signature(tampered, sig, self.app_secret))

    def test_meta_webhook_missing_secret_always_rejects(self):
        body = b'{"object":"page"}'
        from apps.integrations.services.meta_webhook_service import validate_meta_signature
        self.assertFalse(validate_meta_signature(body, 'sha256=anything', ''))

    def test_whatsapp_webhook_valid_signature_accepted(self):
        body = b'{"object":"whatsapp_business_account","entry":[]}'
        sig = self._make_sig(body, self.app_secret)
        from apps.whatsapp.services.webhook_service import validate_signature
        self.assertTrue(validate_signature(body, sig, self.app_secret))

    def test_meta_webhook_uses_constant_time_comparison(self):
        """Confirm constant-time comparison is used (hmac.compare_digest)."""
        import inspect
        from apps.integrations.services import meta_webhook_service
        source = inspect.getsource(meta_webhook_service.validate_meta_signature)
        self.assertIn('compare_digest', source)

    def test_meta_webhook_post_bad_sig_returns_403(self):
        """In production mode (non-empty META_APP_SECRET), bad sig returns 403."""
        body = json.dumps({'object': 'page', 'entry': []}).encode()
        response = self.client.post(
            reverse('meta_webhook'), data=body, content_type='application/json',
            HTTP_X_HUB_SIGNATURE_256='sha256=badhash',
        )
        self.assertEqual(response.status_code, 403)


class TenantIsolationAuditTests(IntegrationsBaseTestCase):
    """
    Verify strict tenant isolation across channel connections, tokens, and conversations.
    """

    def _make_fb_conn(self, business, page_id, token='tok-biz-a'):
        conn = ChannelConnection(
            business=business,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
            display_name='FB Page',
            external_account_id=page_id,
            status=ChannelConnection.Status.CONNECTED,
        )
        conn.set_access_token(token)
        conn.save()
        return conn

    def test_business_cannot_read_another_business_connections(self):
        conn_a = self._make_fb_conn(self.business, 'PAGE_AUDIT_A', 'secret-token-business-a')
        conn_b = self._make_fb_conn(self.other_business, 'PAGE_AUDIT_B', 'secret-token-business-b')
        biz_a_connections = ChannelConnection.objects.filter(business=self.business)
        self.assertIn(conn_a, biz_a_connections)
        self.assertNotIn(conn_b, biz_a_connections)

    def test_access_token_not_in_html_response(self):
        self._make_fb_conn(self.business, 'PAGE_TOKEN_HTML', 'SHOULD_NOT_APPEAR_IN_HTML_AUDIT')
        response = self.client.get(reverse('connected_accounts'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('SHOULD_NOT_APPEAR_IN_HTML_AUDIT', response.content.decode())

    def test_oauth_state_cross_business_rejection(self):
        """An OAuth state token generated for business A cannot be used for business B."""
        state = OAuthState.generate(
            business=self.business, user=self.owner,
            provider=OAuthState.Provider.FACEBOOK,
        )
        with self.assertRaises(ValueError):
            FacebookOAuthService.validate_callback_state(
                state.state_token, self.owner,
                current_business=self.other_business,
            )

    def test_oauth_state_single_use_enforcement(self):
        state = OAuthState.generate(
            business=self.business, user=self.owner,
            provider=OAuthState.Provider.FACEBOOK,
        )
        FacebookOAuthService.validate_callback_state(state.state_token, self.owner, self.business)
        with self.assertRaises(ValueError):
            FacebookOAuthService.validate_callback_state(state.state_token, self.owner, self.business)

    def test_webhook_event_scoped_to_business(self):
        conn_a = self._make_fb_conn(self.business, 'PAGE_TENANT_AUDIT_A')
        event = WebhookEvent.objects.create(
            provider='meta',
            payload={'object': 'page', 'entry': [{'id': 'PAGE_TENANT_AUDIT_A'}]},
            channel_connection=conn_a,
            business=conn_a.business,
            processing_status=WebhookEvent.Status.RECEIVED,
        )
        self.assertEqual(event.business, self.business)
        self.assertNotEqual(event.business, self.other_business)


class ProductionQueueSafetyAuditTests(IntegrationsBaseTestCase):
    """
    Verify webhook queue safety for production and development modes.
    """

    def _make_webhook_event(self, provider='meta', status=None):
        status = status or WebhookEvent.Status.RECEIVED
        return WebhookEvent.objects.create(
            provider=provider,
            payload={'object': 'page', 'entry': []},
            processing_status=status,
        )

    def test_webhook_persisted_before_dispatch(self):
        body = json.dumps({'object': 'page', 'entry': []}).encode()
        sig = 'sha256=' + hmac.new(self.app_secret.encode(), body, hashlib.sha256).hexdigest()
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            self.client.post(
                reverse('meta_webhook'), data=body, content_type='application/json',
                HTTP_X_HUB_SIGNATURE_256=sig,
            )
        self.assertGreater(WebhookEvent.objects.filter(provider='meta').count(), 0)

    def test_duplicate_delivery_creates_one_event(self):
        body = json.dumps({'object': 'page', 'entry': [{'id': 'DEDUP_PAGE_AUDIT_X'}]}).encode()
        sig = 'sha256=' + hmac.new(self.app_secret.encode(), body, hashlib.sha256).hexdigest()
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            self.client.post(reverse('meta_webhook'), data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
            self.client.post(reverse('meta_webhook'), data=body, content_type='application/json', HTTP_X_HUB_SIGNATURE_256=sig)
        self.assertEqual(WebhookEvent.objects.count(), 1)

    def test_celery_dispatch_failure_event_remains_in_db(self):
        from apps.integrations.tasks import dispatch_meta_webhook_event
        event = self._make_webhook_event()
        with self.settings(WEBHOOK_QUEUE_BACKEND='celery', DEBUG=False):
            with patch('apps.integrations.tasks.process_meta_webhook_task') as mock_task:
                mock_task.delay.side_effect = Exception('Broker unavailable')
                try:
                    dispatch_meta_webhook_event(event.pk)
                except Exception:
                    pass
        self.assertTrue(WebhookEvent.objects.filter(pk=event.pk).exists())

    def test_idempotent_retry_does_not_duplicate_messages(self):
        from apps.unified_inbox.models import Message
        from apps.whatsapp.services.webhook_service import WhatsAppWebhookService

        conn = ChannelConnection(
            business=self.business,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            display_name='WA Idempotent Audit',
            external_phone_number_id='AUDIT_IDMP_ID',
            display_phone_number='+1 555 999 0099',
            status=ChannelConnection.Status.CONNECTED,
        )
        conn.set_access_token('fake-tok')
        conn.set_app_secret('fake-secret')
        conn.save()

        payload = {
            'object': 'whatsapp_business_account',
            'entry': [{'id': 'biz_id', 'changes': [{'field': 'messages', 'value': {
                'metadata': {'display_phone_number': '+1 555 999 0099', 'phone_number_id': 'AUDIT_IDMP_ID'},
                'messages': [{'id': 'wamid.audit_idmp_001', 'from': '15550000099', 'timestamp': '1700000000',
                               'type': 'text', 'text': {'body': 'idempotent audit'}}],
            }}]}],
        }
        event = WebhookEvent.objects.create(
            provider='whatsapp', payload=payload,
            processing_status=WebhookEvent.Status.RECEIVED,
        )
        WhatsAppWebhookService.process_webhook_event(event)
        WhatsAppWebhookService.process_webhook_event(event)  # Retry — must be no-op
        self.assertEqual(Message.objects.filter(external_message_id='wamid.audit_idmp_001').count(), 1)

    def test_sync_backend_calls_execute_directly(self):
        from apps.integrations.tasks import dispatch_meta_webhook_event
        event = self._make_webhook_event()
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            with patch('apps.integrations.tasks._execute_process_meta_webhook') as mock_exec:
                dispatch_meta_webhook_event(event.pk)
                mock_exec.assert_called_once_with(event.pk)


class MessengerPolicyAuditTests(IntegrationsBaseTestCase):
    """
    Comprehensive verification of Messenger messaging window policy enforcement.
    """

    def _make_messenger_setup(self, page_id='PAGE_AUDIT_POLICY'):
        from apps.contacts.models import Contact
        conn = ChannelConnection(
            business=self.business,
            channel_type=ChannelConnection.ChannelType.FACEBOOK,
            display_name='FB Page Audit',
            external_account_id=page_id,
            status=ChannelConnection.Status.CONNECTED,
        )
        conn.set_access_token('page-tok')
        conn.save()
        contact = Contact.objects.create(
            business=self.business, full_name='Policy Audit User',
            source=Contact.Source.FACEBOOK, status=Contact.Status.NEW,
            notes='Facebook Messenger Contact\npsid:111222333444',
        )
        conv = Conversation.objects.create(
            business=self.business, channel_connection=conn,
            contact=contact, channel_type=ChannelConnection.ChannelType.FACEBOOK,
        )
        return conn, contact, conv

    def test_no_messages_window_none(self):
        _, _, conv = self._make_messenger_setup()
        eligible, reason, window_type, _ = MessengerService.check_messaging_eligibility(conv)
        self.assertFalse(eligible)
        self.assertEqual(window_type, 'NONE')

    def test_within_24h_window_eligible(self):
        from apps.unified_inbox.models import Message
        _, contact, conv = self._make_messenger_setup()
        Message.objects.create(
            business=self.business, conversation=conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Hi audit', delivery_status=Message.DeliveryStatus.RECEIVED,
        )
        eligible, _, window_type, _ = MessengerService.check_messaging_eligibility(conv)
        self.assertTrue(eligible)
        self.assertEqual(window_type, 'STANDARD_24H')

    def test_expired_24h_blocks(self):
        from apps.unified_inbox.models import Message
        _, contact, conv = self._make_messenger_setup()
        old = Message.objects.create(
            business=self.business, conversation=conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Old', delivery_status=Message.DeliveryStatus.RECEIVED,
        )
        Message.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=25))
        eligible, _, window_type, _ = MessengerService.check_messaging_eligibility(conv)
        self.assertFalse(eligible)
        self.assertEqual(window_type, 'EXPIRED')

    def test_ad_referral_7day_window_eligible(self):
        from apps.unified_inbox.models import Message
        _, contact, conv = self._make_messenger_setup('PAGE_AD_AUDIT')
        old = Message.objects.create(
            business=self.business, conversation=conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Ad click', delivery_status=Message.DeliveryStatus.RECEIVED,
        )
        Message.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=48))
        conv.metadata = {'referral': {'is_ad_referral': True, 'source': 'ADS', 'ad_id': '99887', 'window_hours': 168}}
        conv.save()
        with self.settings(MESSENGER_AD_REFERRAL_WINDOW_HOURS=168):
            eligible, _, window_type, _ = MessengerService.check_messaging_eligibility(conv)
        self.assertTrue(eligible)
        self.assertEqual(window_type, 'AD_REFERRAL_EXTENDED')

    def test_expired_ad_window_blocks(self):
        from apps.unified_inbox.models import Message
        _, contact, conv = self._make_messenger_setup('PAGE_AD_EXPIRED')
        old = Message.objects.create(
            business=self.business, conversation=conv,
            sender_type=Message.SenderType.CONTACT, sender_contact=contact,
            direction=Message.Direction.INBOUND, message_type=Message.MessageType.TEXT,
            text_content='Old ad click', delivery_status=Message.DeliveryStatus.RECEIVED,
        )
        Message.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(hours=200))
        conv.metadata = {'referral': {'is_ad_referral': True, 'source': 'ADS', 'ad_id': '11223', 'window_hours': 168}}
        conv.save()
        with self.settings(MESSENGER_AD_REFERRAL_WINDOW_HOURS=168):
            eligible, _, _, _ = MessengerService.check_messaging_eligibility(conv)
        self.assertFalse(eligible)


class SystemCheckAuditTests(IntegrationsBaseTestCase):
    """
    Verify Django system checks for webhook queue configuration.
    """

    def test_sync_debug_no_errors(self):
        from apps.integrations.checks import check_webhook_queue_config
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync', DEBUG=True):
            errors = [e for e in check_webhook_queue_config(app_configs=None) if e.id.startswith('integrations.E')]
            self.assertEqual(len(errors), 0)

    def test_sync_production_produces_warning(self):
        from apps.integrations.checks import check_webhook_queue_config
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync', DEBUG=False):
            ids = [e.id for e in check_webhook_queue_config(app_configs=None)]
            self.assertIn('integrations.W001', ids)

    def test_celery_missing_broker_debug_produces_warning(self):
        from apps.integrations.checks import check_webhook_queue_config
        with self.settings(WEBHOOK_QUEUE_BACKEND='celery', CELERY_BROKER_URL='', DEBUG=True):
            ids = [e.id for e in check_webhook_queue_config(app_configs=None)]
            self.assertIn('integrations.W002', ids)

    def test_celery_missing_broker_production_produces_error(self):
        from apps.integrations.checks import check_webhook_queue_config
        with self.settings(WEBHOOK_QUEUE_BACKEND='celery', CELERY_BROKER_URL='', DEBUG=False):
            ids = [e.id for e in check_webhook_queue_config(app_configs=None)]
            self.assertIn('integrations.E001', ids)

    def test_celery_configured_debug_no_errors(self):
        from apps.integrations.checks import check_webhook_queue_config
        with self.settings(WEBHOOK_QUEUE_BACKEND='celery', CELERY_BROKER_URL='redis://127.0.0.1:6379/0', DEBUG=True):
            error_ids = [e.id for e in check_webhook_queue_config(app_configs=None) if e.id.startswith('integrations.E')]
            self.assertEqual(len(error_ids), 0)


class WebhookRoutingAuditTests(IntegrationsBaseTestCase):
    """
    Verify correct webhook object type routing for Meta endpoint.
    """

    def _post_meta_webhook(self, payload_dict):
        body = json.dumps(payload_dict).encode()
        sig = 'sha256=' + hmac.new(self.app_secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            reverse('meta_webhook'), data=body, content_type='application/json',
            HTTP_X_HUB_SIGNATURE_256=sig,
        )

    def test_page_object_persisted_as_meta_event(self):
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            response = self._post_meta_webhook({'object': 'page', 'entry': []})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(WebhookEvent.objects.filter(provider='meta').count(), 1)

    def test_instagram_object_persisted_as_meta_event(self):
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            response = self._post_meta_webhook({'object': 'instagram', 'entry': []})
        self.assertEqual(response.status_code, 200)

    def test_unknown_object_acknowledged_200(self):
        with self.settings(WEBHOOK_QUEUE_BACKEND='sync'):
            response = self._post_meta_webhook({'object': 'unknown_type_audit', 'entry': []})
        self.assertEqual(response.status_code, 200)

    def test_meta_webhook_get_valid_challenge_echoed(self):
        response = self.client.get(
            reverse('meta_webhook'),
            {'hub.mode': 'subscribe', 'hub.verify_token': self.verify_token, 'hub.challenge': 'audit_challenge_xyz'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'audit_challenge_xyz', response.content)

    def test_meta_webhook_get_invalid_token_forbidden(self):
        response = self.client.get(
            reverse('meta_webhook'),
            {'hub.mode': 'subscribe', 'hub.verify_token': 'wrong_audit_token', 'hub.challenge': 'xyz'},
        )
        self.assertEqual(response.status_code, 403)
