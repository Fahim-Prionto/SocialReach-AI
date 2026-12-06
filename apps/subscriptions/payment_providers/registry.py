"""Registry of configured subscription payment gateways."""
from __future__ import annotations

from typing import Dict

from .base import PaymentGatewayBase
from .manual import ManualPaymentGateway
from .stripe_provider import StripeGateway

_REGISTRY: Dict[str, PaymentGatewayBase] = {
    'MANUAL': ManualPaymentGateway(),
    'STRIPE': StripeGateway(),
}


def get_payment_gateway(provider_name: str) -> PaymentGatewayBase:
    key = (provider_name or 'MANUAL').strip().upper()
    gw = _REGISTRY.get(key)
    if not gw:
        raise ValueError(f"Unsupported payment provider: '{provider_name}'.")
    return gw


def list_available_gateways() -> list[PaymentGatewayBase]:
    return [gw for gw in _REGISTRY.values() if gw.is_configured()]
