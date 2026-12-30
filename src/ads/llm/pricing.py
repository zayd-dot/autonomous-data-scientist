"""Token pricing used for cost tracking.

USD per 1M tokens (input, output). These are illustrative defaults only — check
your provider's current price list, or override at runtime with
ADS_PRICE_INPUT_PER_M / ADS_PRICE_OUTPUT_PER_M.
"""

from __future__ import annotations

import os

PRICES: dict[str, tuple[float, float]] = {
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


def price_for(model: str) -> tuple[float, float]:
    if os.environ.get("ADS_PRICE_INPUT_PER_M"):
        return float(os.environ["ADS_PRICE_INPUT_PER_M"]), float(os.environ.get("ADS_PRICE_OUTPUT_PER_M", 0))
    if model in PRICES:
        return PRICES[model]
    # longest prefix match handles dated model ids, e.g. "gpt-4.1-mini-2025-04-14"
    best = max((k for k in PRICES if model.startswith(k)), key=len, default=None)
    return PRICES[best] if best else (0.0, 0.0)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = price_for(model)
    return (input_tokens * pin + output_tokens * pout) / 1_000_000
