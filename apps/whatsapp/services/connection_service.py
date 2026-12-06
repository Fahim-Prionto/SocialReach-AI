"""
WhatsApp connection management service.
Handles creation, verification, and disconnection of ChannelConnections.
"""
from __future__ import annotations

import logging

from django.utils import timezone

from apps.integrations.models import ChannelConnection
from apps.whatsapp.services.client import WhatsAppAPIError, WhatsAppClient

logger = logging.getLogger(__name__)


class WhatsAppConnectionService:
    """High-level operations on ChannelConnection records."""

    @staticmethod
    def create_connection(
        business,
        display_name: str,
        phone_number_id: str,
        waba_id: str,
        display_phone_number: str,
        access_token: str,
        app_secret: str = '',
    ) -> ChannelConnection:
        """
        Create (or update) a ChannelConnection for the given business.
        Credentials are encrypted before being saved.
        """
        conn, _ = ChannelConnection.objects.get_or_create(
            business=business,
            channel_type=ChannelConnection.ChannelType.WHATSAPP,
            external_phone_number_id=phone_number_id,
            defaults={
                'display_name': display_name,
                'external_account_id': waba_id,
                'display_phone_number': display_phone_number,
                'status': ChannelConnection.Status.PENDING,
            },
        )
        # Always refresh mutable fields
        conn.display_name = display_name
        conn.external_account_id = waba_id
        conn.display_phone_number = display_phone_number
        conn.set_access_token(access_token)
        if app_secret:
            conn.set_app_secret(app_secret)
        conn.save()
        return conn

    @staticmethod
    def verify_connection(conn: ChannelConnection) -> dict:
        """
        Call the Meta API to verify the connection credentials.
        Updates status to CONNECTED or ERROR.
        Returns the API response dict (never includes the token).
        """
        try:
            client = WhatsAppClient(
                access_token=conn.get_access_token(),
                phone_number_id=conn.external_phone_number_id,
            )
            info = client.get_phone_number_info()
            conn.metadata = info
            conn.mark_connected()
            if info.get('display_phone_number'):
                conn.display_phone_number = info['display_phone_number']
            conn.save(update_fields=[
                'status', 'connected_at', 'last_verified_at', 'metadata', 'display_phone_number',
            ])
            logger.info("ChannelConnection #%d verified successfully.", conn.pk)
            return {'success': True, 'info': info}
        except WhatsAppAPIError as exc:
            conn.mark_error()
            conn.save(update_fields=['status'])
            logger.warning("ChannelConnection #%d verification failed: %s", conn.pk, exc)
            return {'success': False, 'error': str(exc)}

    @staticmethod
    def disconnect(conn: ChannelConnection) -> None:
        """Mark the connection as disconnected (does not delete the record)."""
        conn.mark_disconnected()
        conn.save(update_fields=['status', 'updated_at'])
        logger.info("ChannelConnection #%d disconnected.", conn.pk)

    @staticmethod
    def rotate_credentials(conn: ChannelConnection, new_access_token: str) -> ChannelConnection:
        """Re-encrypt and store a new access token, then verify."""
        conn.set_access_token(new_access_token)
        conn.save(update_fields=['access_token_encrypted', 'updated_at'])
        WhatsAppConnectionService.verify_connection(conn)
        return conn
