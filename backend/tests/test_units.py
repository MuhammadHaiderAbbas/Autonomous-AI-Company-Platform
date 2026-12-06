"""Unit tests: scoring, schemas, routing, pricing and the AI gateway's budget enforcement."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.ai.gateway import AIGateway, parse_route
from app.ai.pricing import price_for
from app.ai.providers.mock_provider import MockProvider
from app.ai.schema_utils import OutputValidationError, parse_output, strict_schema
from app.ai.types import BudgetExceeded, LLMRequest, LLMResult, ProviderError, UnpricedModel
from app.config import get_settings
from app.db import Scope, new_session
from app.models import Company, ModelUsage
from app.orchestration import outputs as o
from app.orchestration.scoring import qualify, weighted_score
from tests.conftest import create_company, register

SETTINGS = get_settings().default_company_settings


def test_weights_sum_to_one():
    assert abs(sum(o.CRITERIA_WEIGHTS.values()) - 1.0) < 1e-9


def test_weighted_score():
    ratings = o.Ratings(market_demand=100, problem_severity=100, revenue_potential=100,
                        competition_differentiation=0, development_feasibility=100, operating_costs=0,
                        acquisition_feasibility=0, security_legal_risk=0)
    assert weighted_score(ratings) == 65.0


def test_qualification_rules():
    ok = qualify(score=75, verified_sources=2, distinct_providers=2, target_customer="SMEs", mvp_feasible=True,
                 critical_risks=[], settings=SETTINGS)
    assert ok.qualifies and ok.reasons == []
    bad = qualify(score=69.9, verified_sources=1, distinct_providers=1, target_customer=" ", mvp_feasible=False,
                  critical_risks=["GDPR"], settings=SETTINGS)
    assert not bad.qualifies and len(bad.reasons) == 6


def test_strict_schema_requires_every_field_and_forbids_extras():
    schema = strict_schema(o.ResearchFindings)

    def walk(node):
        if isinstance(node, dict):
            assert "$ref" not in node and "minimum" not in node
            if node.get("type") == "object" and "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)


def test_strict_schema_keeps_fields_named_like_schema_keywords():
    """A field called 'title' (or 'format', 'default'...) is a field, not a keyword to drop. Dropping it made real
    models leave it out (the schema forbids extra fields), and every answer with one failed validation."""
    proposal = strict_schema(o.ResearchFindings)["properties"]["opportunities"]["items"]
    assert "title" in proposal["properties"] and "title" in proposal["required"]
    assert "title" not in proposal["properties"]["title"]  # the keyword is still dropped from the field's own schema
    models = [cls for cls in vars(o).values()
              if isinstance(cls, type) and issubclass(cls, o.BaseModel) and cls is not o.BaseModel]
    assert len(models) > 20
    for model in models:
        schema = strict_schema(model)
        assert set(schema["properties"]) == set(model.model_fields), model.__name__
        assert set(schema["required"]) == set(model.model_fields), model.__name__


def test_parse_output_validates_ranges():
    good = '{"summary": "s", "spend_assessment": "a", "forecast_next_cycle_gbp": 1.5, "forecast_basis": "b", ' \
           '"recommendations": []}'
    assert parse_output(o.FinanceReview, f"```json\n{good}\n```").forecast_next_cycle_gbp == 1.5
    with pytest.raises(OutputValidationError):
        parse_output(o.FinanceReview, good.replace("1.5", "-3"))
    with pytest.raises(OutputValidationError):
        parse_output(o.FinanceReview, "not json at all")


def test_parse_route_keeps_colons_in_model_names():
    assert parse_route("anthropic:claude-opus-5-5, ollama:qwen3:8b") == [
        ("anthropic", "claude-opus-5-5"), ("ollama", "qwen3:8b")]
    with pytest.raises(ValueError):
        parse_route("anthropic")


def test_pricing():
    settings = get_settings()
    assert price_for(settings, "anthropic", "claude-opus-5-5") == (4.0, 20.0)
    assert price_for(settings, "anthropic", "claude-haiku-5-5", input_tokens=150_000) == (0.5, 2.5)
    assert price_for(settings, "ollama", "anything") == (0.0, 0.0)
    with pytest.raises(UnpricedModel):
        price_for(settings, "openai", "unknown-model")


class CountingProvider(MockProvider):
    def __init__(self, name: str, fail: bool = False):
        self.name, self.fail, self.calls = name, fail, 0

    def is_configured(self) -> bool:
        return True

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        self.calls += 1
        if self.fail:
            raise ProviderError("simulated outage")
        result = await super().generate(request, model)
        result.provider, result.model = self.name, model
        return result


def _request() -> LLMRequest:
    return LLMRequest(system="s", prompt="p", output_schema=strict_schema(o.FinanceReview), max_tokens=1000,
                      purpose="finance.review", hints={"spend": "0", "budget": "1"})


async def _company(client, budget: str) -> uuid.UUID:
    headers = await register(client)
    return uuid.UUID((await create_company(client, headers, ai_budget_limit=budget))["id"])


async def test_gateway_refuses_calls_that_could_exceed_budget(client):
    cid = await _company(client, "0.001")
    provider = CountingProvider("anthropic")
    gateway = AIGateway(get_settings(), providers={"anthropic": provider})
    with pytest.raises(BudgetExceeded):
        await gateway.generate(_request(), company_id=cid, tier="strategic", route_override="anthropic:claude-opus-5-5")
    assert provider.calls == 0


async def test_gateway_records_usage_and_spend(client):
    cid = await _company(client, "1")
    gateway = AIGateway(get_settings(), providers={"anthropic": CountingProvider("anthropic")})
    result = await gateway.generate(_request(), company_id=cid, tier="economy",
                                    route_override="anthropic:claude-haiku-5-5")
    assert result.cost > 0
    async with new_session(Scope(company_id=cid)) as session:
        company = await session.get(Company, cid)
        usage = (await session.execute(select(ModelUsage))).scalars().all()
    assert Decimal(company.ai_spend) == result.cost
    assert len(usage) == 1 and usage[0].input_tokens == result.input_tokens and usage[0].success


async def test_gateway_falls_back_to_next_provider(client):
    cid = await _company(client, "1")
    broken = CountingProvider("openai_compatible", fail=True)
    gateway = AIGateway(get_settings(), providers={"openai_compatible": broken, "mock": MockProvider()})
    route = "openai_compatible:llama,mock:mock-strategic"
    get_settings().model_prices_json = '{"openai_compatible:llama": [0, 0]}'
    try:
        result = await gateway.generate(_request(), company_id=cid, tier="strategic", route_override=route)
    finally:
        get_settings().model_prices_json = ""
    assert result.provider == "mock" and broken.calls == 1
    async with new_session(Scope(company_id=cid)) as session:
        usage = (await session.execute(select(ModelUsage).order_by(ModelUsage.created_at))).scalars().all()
    assert [u.success for u in usage] == [False, True]
    assert "simulated outage" in usage[0].error


class CutOffProvider(CountingProvider):
    """Charges for a reply that stopped at max_tokens, like a real paid API."""

    def output_budget(self, request: LLMRequest, model: str) -> int:
        return request.max_tokens * 3  # e.g. room to think

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        self.calls += 1
        raise ProviderError("response truncated at max_tokens", billed=(2000, 3000, model))


async def test_gateway_bills_cut_off_replies_and_prices_the_providers_budget(client):
    cid = await _company(client, "1")
    gateway = AIGateway(get_settings(), providers={"anthropic": CutOffProvider("anthropic"), "mock": MockProvider()})
    result = await gateway.generate(_request(), company_id=cid, tier="strategic",
                                    route_override="anthropic:claude-opus-5-5,mock:mock-strategic")
    assert result.provider == "mock"
    async with new_session(Scope(company_id=cid)) as session:
        company = await session.get(Company, cid)
        usage = (await session.execute(select(ModelUsage).order_by(ModelUsage.created_at))).scalars().all()
    failed = usage[0]
    assert not failed.success and "truncated" in failed.error
    assert (failed.input_tokens, failed.output_tokens) == (2000, 3000) and failed.cost > 0
    assert Decimal(company.ai_spend) == failed.cost  # the cut-off reply counts against the budget

    # The budget check prices what the provider sends (3x max_tokens here), not just request.max_tokens.
    tight = await _company(client, "0.04")  # enough for 1000 output tokens of Opus, not 3000
    with pytest.raises(BudgetExceeded):
        await AIGateway(get_settings(), providers={"anthropic": CutOffProvider("anthropic")}).generate(
            _request(), company_id=tight, tier="strategic", route_override="anthropic:claude-opus-5-5")


async def test_gateway_fails_closed_for_unpriced_models(client):
    cid = await _company(client, "1")
    provider = CountingProvider("openai")
    gateway = AIGateway(get_settings(), providers={"openai": provider})
    with pytest.raises(ProviderError, match="No price configured"):
        await gateway.generate(_request(), company_id=cid, tier="strategic", route_override="openai:mystery-model")
    assert provider.calls == 0
