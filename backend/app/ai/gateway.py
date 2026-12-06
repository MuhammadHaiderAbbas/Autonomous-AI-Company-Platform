"""Central AI gateway. All model calls in the platform go through here.

Responsibilities:
* route a request to a provider/model chain by tier (``strategic`` or ``economy``), with fallback to the
  next entry when a provider fails;
* refuse a call that could push a company over its AI budget (checked *before* the call, using the
  worst-case cost of the request);
* record every call (tokens, cost, latency, errors) in ``model_usage`` and the company's running spend.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select, update

from app.ai.pricing import cost_in_currency, estimate_input_tokens, price_for
from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.mock_provider import MockProvider
from app.ai.providers.ollama_provider import OllamaProvider
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.types import AIProvider, BudgetExceeded, LLMRequest, LLMResult, ProviderError, UnpricedModel
from app.config import Settings, get_settings
from app.db import Scope, new_session
from app.models import Company, ModelUsage

TIERS = ("strategic", "economy")


def parse_route(route: str) -> list[tuple[str, str]]:
    """'anthropic:claude-opus-5-5,ollama:qwen3:8b' -> [('anthropic', 'claude-opus-5-5'), ('ollama', 'qwen3:8b')]"""
    if route.strip().lower() == "auto":
        return []  # valid; resolved per tier by AIGateway.route_for
    chain = []
    for entry in route.split(","):
        entry = entry.strip()
        if not entry:
            continue
        provider, _, model = entry.partition(":")
        if not model:
            raise ValueError(f"Invalid AI route entry '{entry}', expected provider:model")
        chain.append((provider.strip(), model.strip()))
    if not chain:
        raise ValueError("Empty AI route")
    return chain


# AUTO routes: the models used for each provider whose key is set, best first. Without any key: simulation.
AUTO_MODELS: dict[str, dict[str, str]] = {
    "strategic": {"anthropic": "claude-opus-5-5", "gemini": "gemini-flash-latest", "groq": "openai/gpt-oss-120b"},
    "economy": {"anthropic": "claude-haiku-5-5", "gemini": "gemini-flash-lite-latest", "groq": "openai/gpt-oss-20b"},
}
AUTO_KEYS = {"anthropic": "anthropic_api_key", "gemini": "gemini_api_key", "groq": "groq_api_key"}


def auto_route(settings: Settings, tier: str) -> str:
    """The route 'auto' stands for: every provider with a key, best first, so a failing or rate-limited one gives
    way to the next. Free-key providers (Gemini, Groq) cost nothing while AI_FREE_TIER is true.

    The strategic tier then falls back to the economy models: when every strong model is overloaded (Gemini answers
    503 at busy times), a lighter model's answer beats a failed attempt and a retry minutes later."""
    tiers = [tier, "economy"] if tier == "strategic" else [tier]
    chain = [f"{provider}:{AUTO_MODELS[t][provider]}" for t in tiers for provider in AUTO_MODELS[t]
             if getattr(settings, AUTO_KEYS[provider])]
    return ",".join(dict.fromkeys(chain)) or f"mock:mock-{tier}"


def default_providers(settings: Settings) -> dict[str, AIProvider]:
    return {
        "anthropic": AnthropicProvider(settings),
        "openai": OpenAIProvider(settings),
        "gemini": OpenAIProvider(settings, preset="gemini"),
        "groq": OpenAIProvider(settings, preset="groq"),
        "openai_compatible": OpenAIProvider(settings, compatible=True),
        "ollama": OllamaProvider(settings),
        "mock": MockProvider(),
    }


class AIGateway:
    def __init__(self, settings: Settings | None = None, providers: dict[str, AIProvider] | None = None):
        self.settings = settings or get_settings()
        self.providers = providers if providers is not None else default_providers(self.settings)

    def route_for(self, tier: str, override: str | None = None) -> list[tuple[str, str]]:
        if tier not in TIERS:
            raise ValueError(f"Unknown model tier '{tier}'")
        default = self.settings.ai_route_strategic if tier == "strategic" else self.settings.ai_route_economy
        route = override or default
        if route.strip().lower() == "auto":
            route = auto_route(self.settings, tier)
        return parse_route(route)

    def simulation_mode(self) -> bool:
        return all(p == "mock" for tier in TIERS for p, _ in self.route_for(tier))

    async def generate(
        self,
        request: LLMRequest,
        *,
        company_id: uuid.UUID,
        tier: str,
        route_override: str | None = None,
        agent_id: uuid.UUID | None = None,
        task_id: uuid.UUID | None = None,
    ) -> LLMResult:
        errors: list[str] = []
        for provider_name, model in self.route_for(tier, route_override):
            provider = self.providers.get(provider_name)
            if provider is None or not provider.is_configured():
                errors.append(f"{provider_name}:{model} not configured")
                continue
            try:
                prices = price_for(self.settings, provider_name, model)
            except UnpricedModel as exc:
                errors.append(str(exc))
                continue

            input_estimate = estimate_input_tokens(request.system + request.prompt)
            # A provider may send more than request.max_tokens (Claude gets room to think): price what it sends.
            budget = getattr(provider, "output_budget", lambda r, m: r.max_tokens)(request, model)
            worst_case = cost_in_currency(self.settings, prices, input_estimate, budget)
            await self._check_budget(company_id, worst_case)

            try:
                result = await provider.generate(request, model)
            except ProviderError as exc:
                spent = None
                if exc.billed:  # failed, but the provider still charges for the tokens used
                    input_tokens, output_tokens, served_by = exc.billed
                    spent = LLMResult(text="", input_tokens=input_tokens, output_tokens=output_tokens,
                                      provider=provider_name, model=served_by)
                    spent.cost = self._cost(provider_name, spent, prices)
                await self._record(company_id, agent_id, task_id, request.purpose, provider_name,
                                   spent.model if spent else model, spent, error=str(exc))
                errors.append(f"{provider_name}:{model}: {exc}")
                continue

            result.cost = self._cost(provider_name, result, prices)
            await self._record(company_id, agent_id, task_id, request.purpose, provider_name, result.model, result)
            return result
        raise ProviderError("No AI provider could serve the request: " + "; ".join(errors))

    def _cost(self, provider_name: str, result: LLMResult, prices: tuple[float, float]) -> Decimal:
        try:
            actual_prices = price_for(self.settings, provider_name, result.model, result.input_tokens)
        except UnpricedModel:
            actual_prices = prices  # served by a fallback model we have no price for; bill as requested
        return cost_in_currency(self.settings, actual_prices, result.input_tokens, result.output_tokens)

    async def _check_budget(self, company_id: uuid.UUID, worst_case: Decimal) -> None:
        async with new_session(Scope(company_id=company_id)) as session:
            company = (await session.execute(select(Company).where(Company.id == company_id))).scalar_one()
            available = Decimal(company.ai_budget_limit) - Decimal(company.ai_spend)
            if worst_case > available:
                raise BudgetExceeded(worst_case, available)

    async def _record(
        self,
        company_id: uuid.UUID,
        agent_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        purpose: str,
        provider: str,
        model: str,
        result: LLMResult | None,
        error: str | None = None,
    ) -> None:
        async with new_session(Scope(company_id=company_id)) as session:
            session.add(
                ModelUsage(
                    company_id=company_id,
                    agent_id=agent_id,
                    task_id=task_id,
                    purpose=purpose[:80],
                    provider=provider,
                    model=model[:150],
                    input_tokens=result.input_tokens if result else 0,
                    output_tokens=result.output_tokens if result else 0,
                    cost=result.cost if result else Decimal(0),
                    latency_ms=result.latency_ms if result else 0,
                    success=error is None,
                    error=error[:2000] if error else None,
                )
            )
            if result is not None and result.cost > 0:
                await session.execute(
                    update(Company).where(Company.id == company_id).values(ai_spend=Company.ai_spend + result.cost)
                )
            await session.commit()

    async def provider_status(self) -> list[dict]:
        status = []
        for name, provider in self.providers.items():
            status.append({"provider": name, "configured": provider.is_configured()})
        return status


_gateway: AIGateway | None = None


def get_gateway() -> AIGateway:
    global _gateway
    if _gateway is None:
        _gateway = AIGateway()
    return _gateway
