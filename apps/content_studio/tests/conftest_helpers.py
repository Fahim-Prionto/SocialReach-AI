"""Shared test factory helpers strictly for apps.content_studio tests."""
from __future__ import annotations

import shutil
import tempfile
from io import BytesIO
from PIL import Image
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings

from apps.accounts.models import User
from apps.businesses.models import Business, BusinessMembership
from apps.integrations.models import ChannelConnection

TEST_FERNET_KEY = Fernet.generate_key().decode()


class ContentStudioTestMixin:
    """Applies isolated Fernet key and temporary MEDIA_ROOT per test class."""

    _temp_media = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_media = tempfile.mkdtemp(prefix='cs_test_media_')
        cls._settings_override = override_settings(
            FIELD_ENCRYPTION_KEY=TEST_FERNET_KEY,
            MEDIA_ROOT=cls._temp_media,
            CELERY_TASK_ALWAYS_EAGER=True,
        )
        cls._settings_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._settings_override.disable()
        if cls._temp_media:
            shutil.rmtree(cls._temp_media, ignore_errors=True)
        super().tearDownClass()


class ContentStudioTestCase(ContentStudioTestMixin, TestCase):
    pass


class ContentStudioTransactionTestCase(ContentStudioTestMixin, TransactionTestCase):
    pass


def make_user(email: str, password: str = 'TestPass123!', role: str = User.Role.BUSINESS_ADMIN, is_superuser: bool = False) -> User:
    user = User.objects.create_user(email=email, password=password, role=role)
    if is_superuser:
        user.is_superuser = True
        user.is_staff = True
        user.role = User.Role.SUPER_ADMIN
        user.save()
    return user


def make_business(name: str, owner: User, status: str = Business.Status.APPROVED) -> Business:
    biz = Business.objects.create(name=name, owner=owner, status=status, is_active=True)
    BusinessMembership.objects.get_or_create(
        business=biz,
        user=owner,
        defaults={
            'role': BusinessMembership.Role.BUSINESS_ADMIN,
            'status': BusinessMembership.Status.ACTIVE,
        },
    )
    return biz


def add_member(business: Business, user: User, role: str) -> BusinessMembership:
    membership, _ = BusinessMembership.objects.update_or_create(
        business=business,
        user=user,
        defaults={
            'role': role,
            'status': BusinessMembership.Status.ACTIVE,
        },
    )
    return membership


def make_fb_connection(
    business: Business,
    page_id: str = '1000112233',
    name: str = 'Acme FB Page',
    publish_ready: bool = True,
    token: str = 'fb-page-token-secret',
    status: str = ChannelConnection.Status.CONNECTED,
) -> ChannelConnection:
    metadata = {
        'scopes': ['pages_show_list', 'pages_messaging'] + (['pages_manage_posts'] if publish_ready else []),
        'tasks': ['MESSAGING'] + (['CREATE_CONTENT', 'MANAGE'] if publish_ready else []),
    }
    conn = ChannelConnection.objects.create(
        business=business,
        channel_type=ChannelConnection.ChannelType.FACEBOOK,
        external_account_id=page_id,
        display_name=name,
        status=status,
        metadata=metadata,
    )
    if token:
        conn.set_access_token(token)
        conn.save()
    return conn


def make_ig_connection(
    business: Business,
    ig_id: str = '17841400001',
    name: str = '@acme_ig',
    account_type: str = 'BUSINESS',
    publish_ready: bool = True,
    auth_method: str = 'facebook_login',
    token: str = 'ig-token-secret',
    status: str = ChannelConnection.Status.CONNECTED,
) -> ChannelConnection:
    scopes = ['instagram_basic', 'instagram_manage_messages']
    if publish_ready:
        scopes.append(
            'instagram_business_content_publish' if auth_method == 'instagram_login' else 'instagram_content_publish'
        )
    conn = ChannelConnection.objects.create(
        business=business,
        channel_type=ChannelConnection.ChannelType.INSTAGRAM,
        external_account_id=ig_id,
        display_name=name,
        status=status,
        metadata={
            'account_type': account_type,
            'auth_method': auth_method,
            'scopes': scopes,
        },
    )
    if token:
        conn.set_access_token(token)
        conn.save()
    return conn


def make_png_upload(filename: str = 'sample.png', width: int = 120, height: int = 80) -> SimpleUploadedFile:
    buf = BytesIO()
    img = Image.new('RGB', (width, height), color=(64, 128, 220))
    img.save(buf, format='PNG')
    return SimpleUploadedFile(filename, buf.getvalue(), content_type='image/png')


def make_mp4_upload(filename: str = 'clip.mp4') -> SimpleUploadedFile:
    payload = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08free'
    return SimpleUploadedFile(filename, payload, content_type='video/mp4')
