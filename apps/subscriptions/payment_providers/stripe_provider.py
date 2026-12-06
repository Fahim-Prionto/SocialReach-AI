"""
Stripe Payment Gateway Adapter (configured via environment variables).
Never hardcodes keys; verifies Stripe-Signature HMAC-SHA256 webhooks.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from decimal import Decimal
from typing import Any

from django.conf import settings

from .base import CheckoutResult, PaymentGatewayBase, VerificationResult


class StripeGateway(PaymentGatewayBase):
    provider_name = 'STRIPE'
    display_name = 'Stripe (Card / Automated)'
    requires_manual_verification = False

    @staticmethod
    def _secret_key() -> str:
        return getattr(settings, 'STRIPE_SECRET_KEY', '') or os.getenv('STRIPE_SECRET_KEY', '')

    @staticmethod
    def _webhook_secret() -> str:
        return getattr(settings, 'STRIPE_WEBHOOK_SECRET', '') or os.getenv('STRIPE_WEBHOOK_SECRET', '')

    def is_configured(self) -> bool:
        return bool(self._secret_key())

    def create_checkout(
        self,
        *,
        transaction_reference: str,
        amount: Decimal,
        currency: str,
        description: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, Any] | None = None,
    ) -> CheckoutResult:
        if not self.is_configured():
            raise RuntimeError("Stripe is not configured (STRIPE_SECRET_KEY missing).")
        import requests
        unit_amount = int((amount * Decimal('100')).quantize(Decimal('1')))
        resp = requests.post(
            'https://api.stripe.com/v1/checkout/sessions',
            auth=(self._secret_key(), ''),
            data={
                'mode': 'payment',
                'success_url': success_url,
                'cancel_url': cancel_url,
                'client_reference_id': transaction_reference,
                'line_items[0][price_data][currency]': currency.lower(),
                'line_items[0][price_data][unit_amount]': unit_amount,
                'line_items[0][price_data][product_data][name]': description[:120],
                'line_items[0][quantity]': 1,
            },
            timeout=15,
        )
        data = resp.json()
        if not resp.ok:
            raise RuntimeError(data.get('error', {}).get('message', 'Stripe checkout creation failed.'))
        return CheckoutResult(
            provider=self.provider_name,
            transaction_reference=transaction_reference,
            status='PENDING',
            redirect_url=data.get('url', ''),
            client_payload={'session_id': data.get('id', '')},
        )

    def verify_payment(self, *, transaction_reference: str, payload: dict[str, Any] | None = None) -> VerificationResult:
        if not self.is_configured():
            return VerificationResult(verified=False, status='FAILED', message='STRIPE_SECRET_KEY not configured.')
        session_id = (payload or {}).get('session_id', '')
        if not session_id:
            return VerificationResult(verified=False, status='PENDING', message='Missing Stripe session_id.')
        import requests
        resp = requests.get(
            f'https://api.stripe.com/v1/checkout/sessions/{session_id}',
            auth=(self._secret_key(), ''),
            timeout=15,
        )
        if not resp.ok:
            return VerificationResult(verified=False, status='FAILED', message='Stripe verification lookup failed.')
        data = resp.json()
        paid = data.get('payment_status') == 'paid'
        amt = Decimal(str(data.get('amount_total', 0))) / Decimal('100')
        return VerificationResult(
            verified=paid,
            status='SUCCEEDED' if paid else 'PENDING',
            provider_reference=session_id,
            amount=amt,
            currency=str(data.get('currency', '')).upper(),
            raw_payload=data,
        )

    def verify_webhook_signature(self, *, raw_body: bytes, headers: dict[str, str]) -> bool:
        secret = self._webhook_secret()
        if not secret:
            return False
        sig_header = headers.get('Stripe-Signature') or headers.get('HTTP_STRIPE_SIGNATURE') or ''
        parts = dict(item.split('=', 1) for item in sig_header.split(',') if '=' in item)
        ts = parts.get('t', '')
        v1 = parts.get('v1', '')
        if not ts or not v1:
            return False
        try:
            if abs(time.time() - int(ts)) > 300:
                return False
        except ValueError:
            return False
        signed_payload = f"{ts}.{raw_body.decode('utf-8', errors='replace')}".encode('utf-8')
        expected = hmac.new(secret.encode('utf-8'), signed_payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, v1)
