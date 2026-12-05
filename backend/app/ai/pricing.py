"""Model prices in USD per million tokens, and cost estimation in the company's currency.

Prices change. Anthropic first-party prices below were current when this file was written; override or
extend them with MODEL_PRICES_JSON. Paid models without a price are refused, because the budget could
not be enforced for them.
"""

from __future__ import annotations

from decimal import Decimal

from app.ai.types import UnpricedModel
from app.config import Settings

ANTHROPIC_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-fable-5": (10.00, 50.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}
# Claude Haiku 5.5 is billed at a higher rate for prompts over 100K tokens.
LONG_PROMPT_PRICES = {"claude-haiku-5-5": (100_000, (0.50, 2.50))}

FREE_PROVIDERS = {"mock", "ollama"}
# Free API keys (no card): free while AI_FREE_TIER is true. A price in MODEL_PRICES_JSON wins, for paid accounts.
FREE_TIER_PROVIDERS = {"gemini", "groq"}


def price_for(settings: Settings, provider: str, model: str, input_tokens: int = 0) -> tuple[float, float]:
    """USD per million tokens (input, output)."""
    if provider in FREE_PROVIDERS:
        return (0.0, 0.0)
    extra = settings.extra_model_prices
    if f"{provider}:{model}" in extra:
        return extra[f"{provider}:{model}"]
    if provider in FREE_TIER_PROVIDERS and settings.ai_free_tier:
        return (0.0, 0.0)
    if provider == "anthropic" and model in ANTHROPIC_PRICES:
        if model in LONG_PROMPT_PRICES and input_tokens > LONG_PROMPT_PRICES[model][0]:
            return LONG_PROMPT_PRICES[model][1]
        return ANTHROPIC_PRICES[model]
    raise UnpricedModel(
        f"No price configured for {provider}:{model}. Add it to MODEL_PRICES_JSON so the AI budget can be "
        "enforced."
    )


def cost_in_currency(settings: Settings, prices: tuple[float, float], input_tokens: int, output_tokens: int) -> Decimal:
    usd = (input_tokens * prices[0] + output_tokens * prices[1]) / 1_000_000
    return Decimal(str(round(usd * settings.usd_to_gbp, 6)))


def estimate_input_tokens(text: str) -> int:
    # Deliberately pessimistic (about 3 characters per token) so the budget check errs on the safe side.
    return max(1, len(text) // 3)
