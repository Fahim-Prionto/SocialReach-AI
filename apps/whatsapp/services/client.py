"""
WhatsApp Business Cloud API HTTP client.

Uses the official Meta Graph API — no unofficial third-party libraries.
Credentials (access_token, phone_number_id) come from ChannelConnection records
and are NEVER logged.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

GRAPH_API_BASE = 'https://graph.facebook.com'

# HTTP status codes that are worth retrying
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_BACKOFF_BASE = 1.5  # seconds


class WhatsAppAPIError(Exception):
    """Raised when the Meta Graph API returns a non-retryable error."""

    def __init__(self, message: str, status_code: int = 0, error_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class WhatsAppAmbiguousTimeoutError(WhatsAppAPIError):
    """
    Raised when a non-idempotent POST encounters a ReadTimeout or ambiguous network
    failure after transmission, meaning Meta may have already accepted the message.
    """


class WhatsAppClient:
    """
    Low-level client for the WhatsApp Business Cloud API.

    Parameters
    ----------
    access_token:     Decrypted per-business access token.
    phone_number_id:  Meta Phone Number ID.
    api_version:      Graph API version, e.g. 'v20.0'.
    """

    def __init__(
        self,
        access_token: str,
        phone_number_id: str,
        api_version: str | None = None,
    ) -> None:
        self._access_token = access_token          # keep private; never log
        self.phone_number_id = phone_number_id
        self.api_version = api_version or getattr(settings, 'META_GRAPH_API_VERSION', 'v22.0')
        self.timeout = getattr(settings, 'WHATSAPP_REQUEST_TIMEOUT', 30)

    # ─── Internal helpers ─────────────────────────────────────────────────────

    @property
    def _base_url(self) -> str:
        return f"{GRAPH_API_BASE}/{self.api_version}"

    @property
    def _headers(self) -> dict[str, str]:
        # Authorization header intentionally not logged anywhere below
        return {
            'Authorization': f'Bearer {self._access_token}',
            'Content-Type': 'application/json',
        }

    def _request(
        self,
        method: str,
        path: str,
        retry_on_timeout: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """
        Execute an HTTP request with retry logic.
        Sensitive headers are never passed to the logger.
        When retry_on_timeout=False on non-idempotent POST calls, a ReadTimeout or
        ambiguous RequestException raises WhatsAppAmbiguousTimeoutError instead of
        blindly re-transmitting a potentially accepted message.
        """
        url = f"{self._base_url}/{path}"
        # Log only safe info
        logger.debug("WhatsApp API %s %s", method.upper(), path)

        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                response = requests.request(
                    method,
                    url,
                    headers=self._headers,
                    timeout=self.timeout,
                    **kwargs,
                )
            except requests.ConnectTimeout as exc:
                last_exc = exc
                logger.warning(
                    "WhatsApp API connect timeout (attempt %d/%d): %s",
                    attempt + 1, _MAX_RETRIES, type(exc).__name__,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                continue
            except requests.RequestException as exc:
                if not retry_on_timeout and method.upper() == 'POST':
                    logger.error(
                        "WhatsApp API ambiguous network/timeout error on POST %s (%s) — halting retry to avoid duplicate.",
                        path, type(exc).__name__,
                    )
                    raise WhatsAppAmbiguousTimeoutError(
                        f"Ambiguous provider timeout/network error on POST: {type(exc).__name__}: {exc}",
                        status_code=0,
                    ) from exc
                last_exc = exc
                logger.warning(
                    "WhatsApp API network error (attempt %d/%d): %s",
                    attempt + 1, _MAX_RETRIES, type(exc).__name__,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                continue

            if response.status_code in _RETRYABLE_STATUS:
                logger.warning(
                    "WhatsApp API retryable status %d (attempt %d/%d)",
                    response.status_code, attempt + 1, _MAX_RETRIES,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                last_exc = WhatsAppAPIError(
                    f"HTTP {response.status_code}", status_code=response.status_code
                )
                continue

            # Non-retryable error
            if not response.ok:
                try:
                    error_body = response.json()
                    err = error_body.get('error', {})
                    msg = err.get('message', response.text)
                    code = err.get('code', 0)
                except ValueError:
                    msg = response.text
                    code = 0
                raise WhatsAppAPIError(
                    f"WhatsApp API error {response.status_code}: {msg}",
                    status_code=response.status_code,
                    error_code=code,
                )

            try:
                return response.json()
            except ValueError:
                return {}

        # Exhausted retries
        if isinstance(last_exc, WhatsAppAPIError):
            raise last_exc
        raise WhatsAppAPIError(
            f"Request failed after {_MAX_RETRIES} attempts: {last_exc}"
        )

    # ─── Public API methods ───────────────────────────────────────────────────

    def send_text_message(self, to: str, text: str, retry_on_timeout: bool = True) -> dict[str, Any]:
        """Send a plain-text message to *to* (E.164 without '+')."""
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'text',
            'text': {'preview_url': False, 'body': text},
        }
        return self._request('post', f"{self.phone_number_id}/messages", json=payload, retry_on_timeout=retry_on_timeout)

    def send_template_message(
        self,
        to: str,
        template_name: str,
        language_code: str = 'en',
        components: list[dict[str, Any]] | None = None,
        retry_on_timeout: bool = False,
    ) -> dict[str, Any]:
        """Send an approved Meta WhatsApp Business template message."""
        template_obj: dict[str, Any] = {
            'name': template_name,
            'language': {'code': language_code or 'en'},
        }
        if components:
            template_obj['components'] = components
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'template',
            'template': template_obj,
        }
        return self._request('post', f"{self.phone_number_id}/messages", json=payload, retry_on_timeout=retry_on_timeout)

    def send_message(self, to: str, message_type: str, payload: dict[str, Any], retry_on_timeout: bool = True) -> dict[str, Any]:
        """Generic send — caller supplies full type + payload dict."""
        body = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': message_type,
            **payload,
        }
        return self._request('post', f"{self.phone_number_id}/messages", json=body, retry_on_timeout=retry_on_timeout)

    def get_phone_number_info(self) -> dict[str, Any]:
        """Retrieve display_phone_number and verified_name from the Meta API."""
        return self._request(
            'get',
            self.phone_number_id,
            params={'fields': 'display_phone_number,verified_name,quality_rating'},
        )

    def get_media_url(self, media_id: str) -> dict[str, Any]:
        """Retrieve the temporary media download URL for *media_id*."""
        return self._request('get', media_id)

    def download_media(self, media_url: str) -> bytes:
        """Download binary media from a Meta media URL."""
        response = requests.get(
            media_url,
            headers={'Authorization': f'Bearer {self._access_token}'},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.content
