"""Manual / Offline Bank & MFS Payment Gateway requiring Super Admin verification."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from .base import CheckoutResult, PaymentGatewayBase, VerificationResult


class ManualPaymentGateway(PaymentGatewayBase):
    provider_name = 'MANUAL'
    display_name = 'Manual Payment (Admin Verification)'
    requires_manual_verification = True

    def is_configured(self) -> bool:
        return True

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
        return CheckoutResult(
            provider=self.provider_name,
            transaction_reference=transaction_reference,
            status='PENDING_VERIFICATION',
            redirect_url=success_url,
            client_payload={'message': 'Submitted for Super Admin verification.'},
        )

    def verify_payment(self, *, transaction_reference: str, payload: dict[str, Any] | None = None) -> VerificationResult:
        # Manual payments can ONLY be verified by an authorized Super Admin action
        return VerificationResult(
            verified=False,
            status='PENDING_VERIFICATION',
            provider_reference=transaction_reference,
            message='Awaiting authorized Super Admin verification.',
        )

    def verify_webhook_signature(self, *, raw_body: bytes, headers: dict[str, str]) -> bool:
        return False
