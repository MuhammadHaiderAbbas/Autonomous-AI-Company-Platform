"""Provider adapters against mocked HTTP: checks the exact request each adapter sends and how it reads replies,
without needing API keys or spending money."""

from __future__ import annotations

import json

import anthropic
import httpx2
import openai
import pytest

from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.schema_utils import parse_output, strict_schema
from app.ai.types import LLMRequest, ModelRefusal, ProviderError
from app.config import Settings
from app.orchestration import outputs as o

REVIEW = {"summary": "ok", "spend_assessment": "fine", "forecast_next_cycle_gbp": 0.5, "forecast_basis": "b",
          "recommendations": ["r"]}


def _request() -> LLMRequest:
    return LLMRequest(system="You are the Finance Director.", prompt="Review spend.",
                      output_schema=strict_schema(o.FinanceReview), max_tokens=4000, effort="low",
                      purpose="finance.review")


def _anthropic(handler) -> AnthropicProvider:
    provider = AnthropicProvider(Settings(anthropic_api_key="test-key"))
    provider._client = anthropic.AsyncAnthropic(
        api_key="test-key", max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    )
    return provider


def _message(model: str, stop_reason: str = "end_turn", text: str = json.dumps(REVIEW), **extra) -> dict:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": text}], "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 45}, **extra}


async def test_anthropic_request_shape_and_parsing():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=_message("claude-opus-5-5"))

    result = await _anthropic(handler).generate(_request(), "claude-opus-5-5")
    body = seen["body"]
    assert seen["url"].endswith("/v1/messages")
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert body["fallbacks"] == "default"
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 4000
    assert body["system"] == "You are the Finance Director."
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "thinking" not in body  # always on for this model; controlled with effort
    assert parse_output(o.FinanceReview, result.text).summary == "ok"
    assert (result.input_tokens, result.output_tokens, result.provider) == (120, 45, "anthropic")


async def test_anthropic_haiku_has_no_fallbacks():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        return httpx2.Response(200, json=_message("claude-haiku-5-5"))

    await _anthropic(handler).generate(_request(), "claude-haiku-5-5")
    assert "fallbacks" not in seen["body"] and "server-side-fallback" not in seen["beta"]
    assert seen["body"]["output_config"]["effort"] == "low"


async def test_anthropic_refusal_and_errors():
    refusal = _anthropic(lambda r: httpx2.Response(200, json=_message(
        "claude-opus-5-5", stop_reason="refusal", text="",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "x"})))
    with pytest.raises(ModelRefusal, match="cyber"):
        await refusal.generate(_request(), "claude-opus-5-5")

    overloaded = _anthropic(lambda r: httpx2.Response(
        529, json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}))
    with pytest.raises(ProviderError):
        await overloaded.generate(_request(), "claude-opus-5-5")

    truncated = _anthropic(lambda r: httpx2.Response(200, json=_message("claude-opus-5-5", stop_reason="max_tokens")))
    with pytest.raises(ProviderError, match="truncated"):
        await truncated.generate(_request(), "claude-opus-5-5")


async def test_openai_request_shape_and_parsing():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json={
            "id": "c1", "object": "chat.completion", "created": 1, "model": "some-model",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(REVIEW), "refusal": None}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 30, "total_tokens": 110}})

    provider = OpenAIProvider(Settings(openai_api_key="k"))
    provider._client = openai.AsyncOpenAI(api_key="k", max_retries=0,
                                          http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    result = await provider.generate(_request(), "some-model")
    body = seen["body"]
    assert body["messages"][0] == {"role": "system", "content": "You are the Finance Director."}
    assert body["max_completion_tokens"] == 4000
    assert body["response_format"]["json_schema"]["strict"] is True
    assert (result.input_tokens, result.output_tokens) == (80, 30)
    assert parse_output(o.FinanceReview, result.text).forecast_next_cycle_gbp == 0.5
