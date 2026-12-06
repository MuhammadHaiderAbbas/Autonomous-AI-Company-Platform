"""Shared types for the AI gateway and provider adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol


@dataclass
class LLMRequest:
    system: str
    prompt: str
    output_schema: dict[str, Any] | None = None
    max_tokens: int = 8000
    effort: str | None = None
    purpose: str = ""
    # Structured context used only by the offline simulation provider.
    hints: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    provider: str
    model: str
    stop_reason: str | None = None
    latency_ms: int = 0
    cost: Decimal = Decimal(0)


class AIProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    async def generate(self, request: LLMRequest, model: str) -> LLMResult: ...

    async def health_check(self) -> bool: ...


class ProviderError(Exception):
    """A provider call failed. The gateway records it and tries the next provider in the route.

    billed: (input tokens, output tokens, model) when the provider still charges for the failed call, such as a
    reply cut off at max_tokens, so the gateway counts that spend against the company's budget.
    """

    def __init__(self, message: str, *, billed: tuple[int, int, str] | None = None):
        super().__init__(message)
        self.billed = billed


class ModelRefusal(ProviderError):
    """The model declined the request."""


class BudgetExceeded(Exception):
    def __init__(self, needed: Decimal, available: Decimal):
        super().__init__(f"AI budget exhausted: call may cost up to {needed:.4f}, {available:.4f} left")
        self.needed = needed
        self.available = available


class UnpricedModel(Exception):
    """A paid model has no configured price, so the budget cannot be enforced. Fail closed."""
