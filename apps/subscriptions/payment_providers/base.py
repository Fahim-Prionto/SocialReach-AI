"""Abstract Payment Gateway Interface for Subscription Billing."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass
class CheckoutResult:
    provider: str
    transaction_reference: str
    status: str  # PENDING, PENDING_VERIFICATION, SUCCEEDED
    redirect_url: str = ''
    client_payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationResult:
    verified: bool
    status: str  # SUCCEEDED, FAILED, PENDING
    provider_reference: str = ''
    amount: Decimal = Decimal('0.00')
    currency: str = ''
    message: str = ''
    raw_payload: dict[str, Any] = field(default_factory=dict)


class PaymentGatewayBase(ABC):
    provider_name: str = ''
    display_name: str = ''
    requires_manual_verification: bool = False

    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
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
        ...

    @abstractmethod
    def verify_payment(self, *, transaction_reference: str, payload: dict[str, Any] | None = None) -> VerificationResult:
        ...

    @abstractmethod
    def verify_webhook_signature(self, *, raw_body: bytes, headers: dict[str, str]) -> bool:
        ...
