"""
Estimated Token Cost Calculator for AI Intelligence Engine.
Provides cost estimation for supported OpenAI and future LLM models based on
standard platform pricing per 1M prompt / completion tokens.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, Any

# Pricing in USD per 1,000,000 tokens
MODEL_PRICING: Dict[str, Dict[str, Decimal]] = {
    'gpt-4o-mini': {
        'prompt_per_1m': Decimal('0.15'),
        'completion_per_1m': Decimal('0.60'),
    },
    'gpt-4o': {
        'prompt_per_1m': Decimal('2.50'),
        'completion_per_1m': Decimal('10.00'),
    },
    'gpt-4-turbo': {
        'prompt_per_1m': Decimal('10.00'),
        'completion_per_1m': Decimal('30.00'),
    },
    'gpt-4': {
        'prompt_per_1m': Decimal('30.00'),
        'completion_per_1m': Decimal('60.00'),
    },
    'gpt-3.5-turbo': {
        'prompt_per_1m': Decimal('0.50'),
        'completion_per_1m': Decimal('1.50'),
    },
}

DEFAULT_PRICING = {
    'prompt_per_1m': Decimal('0.15'),
    'completion_per_1m': Decimal('0.60'),
}


def calculate_estimated_cost(
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> Decimal:
    """
    Calculate estimated cost in USD for the given token consumption.
    Returns Decimal with 6 decimal places.
    """
    if prompt_tokens <= 0 and completion_tokens <= 0:
        return Decimal('0.000000')

    norm_model = (model or '').lower().strip()
    pricing = MODEL_PRICING.get(norm_model, DEFAULT_PRICING)

    prompt_cost = (Decimal(prompt_tokens) / Decimal('1000000')) * pricing['prompt_per_1m']
    completion_cost = (Decimal(completion_tokens) / Decimal('1000000')) * pricing['completion_per_1m']

    total = prompt_cost + completion_cost
    return round(total, 6)
