"""
Base HTTP client for Meta Graph API interactions.

Used across Facebook Pages, Messenger, and Instagram services.
Ensures centralized API versioning, secure header handling, retry logic with backoff,
and strict sanitization of tokens in log output.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

GRAPH_API_BASE = 'https://graph.facebook.com'
INSTAGRAM_GRAPH_BASE = 'https://graph.instagram.com'

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_BACKOFF_BASE = 1.5


class MetaAPIError(Exception):
    """Raised when the Meta Graph API returns an error response."""
    def __init__(self, message: str, status_code: int = 0, error_code: int = 0, error_subcode: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.error_subcode = error_subcode


class MetaAmbiguousTimeoutError(MetaAPIError):
    """
    Raised when a non-idempotent POST encounters a ReadTimeout or ambiguous
    network interruption where the provider may have accepted the request.
    """


class MetaBaseClient:
    """
    HTTP client for calling the Meta Graph API and Instagram Graph API.
    Supports centralized API versioning, configurable host (graph.facebook.com vs graph.instagram.com),
    secure header handling, retry logic with exponential backoff, and token sanitization.
    """
    def __init__(
        self,
        access_token: str = '',
        api_version: Optional[str] = None,
        base_host: Optional[str] = None,
    ) -> None:
        self._access_token = access_token
        self.api_version = api_version or getattr(settings, 'META_GRAPH_API_VERSION', 'v22.0')
        self.base_host = (base_host or GRAPH_API_BASE).rstrip('/')
        self.timeout = getattr(settings, 'META_REQUEST_TIMEOUT', getattr(settings, 'WHATSAPP_REQUEST_TIMEOUT', 30))

    @property
    def base_url(self) -> str:
        return f"{self.base_host}/{self.api_version}"

    def _headers(self, custom_headers: Optional[dict[str, str]] = None) -> dict[str, str]:
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }
        if self._access_token:
            headers['Authorization'] = f'Bearer {self._access_token}'
        if custom_headers:
            headers.update(custom_headers)
        return headers

    def request(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
        json_data: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        retry_on_timeout: bool = True,
    ) -> dict[str, Any]:
        """
        Executes an HTTP request to Meta Graph API with exponential retry.
        Credentials are never logged.
        When retry_on_timeout=False on POST calls, ReadTimeout or ambiguous RequestException
        raises MetaAmbiguousTimeoutError instead of blindly retrying.
        """
        clean_path = path.lstrip('/')
        url = f"{self.base_url}/{clean_path}" if not path.startswith('http') else path
        req_headers = self._headers(headers)

        last_exc: Optional[Exception] = None

        for attempt in range(_MAX_RETRIES):
            try:
                response = requests.request(
                    method=method.upper(),
                    url=url,
                    params=params,
                    json=json_data,
                    data=data,
                    headers=req_headers,
                    timeout=self.timeout,
                )
            except requests.ConnectTimeout as exc:
                last_exc = exc
                logger.warning(
                    "Meta API connect timeout (%s %s, attempt %d/%d): %s",
                    method.upper(), clean_path, attempt + 1, _MAX_RETRIES, type(exc).__name__,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                continue
            except requests.RequestException as exc:
                if not retry_on_timeout and method.upper() == 'POST':
                    logger.error(
                        "Meta API ambiguous timeout/network error on POST %s (%s) — halting retry to prevent duplicate.",
                        clean_path, type(exc).__name__,
                    )
                    raise MetaAmbiguousTimeoutError(
                        f"Ambiguous provider timeout/network error on POST: {type(exc).__name__}: {exc}",
                        status_code=0,
                    ) from exc
                last_exc = exc
                logger.warning(
                    "Meta API network error (%s %s, attempt %d/%d): %s",
                    method.upper(), clean_path, attempt + 1, _MAX_RETRIES, type(exc).__name__,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                continue

            if response.status_code in _RETRYABLE_STATUS:
                logger.warning(
                    "Meta API retryable status %d (%s %s, attempt %d/%d)",
                    response.status_code, method.upper(), clean_path, attempt + 1, _MAX_RETRIES,
                )
                time.sleep(_BACKOFF_BASE ** attempt)
                last_exc = MetaAPIError(f"HTTP {response.status_code}", status_code=response.status_code)
                continue

            if not response.ok:
                try:
                    err_obj = response.json().get('error', {})
                    msg = err_obj.get('message', response.text)
                    code = err_obj.get('code', 0)
                    subcode = err_obj.get('error_subcode', 0)
                except ValueError:
                    msg = response.text
                    code = 0
                    subcode = 0

                raise MetaAPIError(
                    f"Meta API error {response.status_code}: {msg}",
                    status_code=response.status_code,
                    error_code=code,
                    error_subcode=subcode,
                )

            try:
                return response.json()
            except ValueError:
                return {}

        if isinstance(last_exc, MetaAPIError):
            raise last_exc
        raise MetaAPIError(f"Meta API request failed after {_MAX_RETRIES} attempts: {last_exc}")
