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


def _stream(message: dict) -> httpx2.Response:
    """The server-sent events the Messages API streams for `message`, as the SDK's stream helper reads them."""
    events = [("message_start", {"type": "message_start", "message": {
        **message, "content": [], "stop_reason": None,
        "usage": {"input_tokens": message["usage"]["input_tokens"], "output_tokens": 1}}})]
    for i, block in enumerate(message["content"]):
        if block["type"] == "text":
            events += [("content_block_start", {"type": "content_block_start", "index": i,
                                                "content_block": {"type": "text", "text": ""}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": i,
                                                "delta": {"type": "text_delta", "text": block["text"]}})]
        else:
            events.append(("content_block_start", {"type": "content_block_start", "index": i, "content_block": block}))
        events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    events += [("message_delta", {"type": "message_delta",
                                  "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None,
                                            "stop_details": message.get("stop_details")},
                                  "usage": {"output_tokens": message["usage"]["output_tokens"]}}),
               ("message_stop", {"type": "message_stop"})]
    body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


async def test_anthropic_request_shape_and_parsing():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        seen["body"] = json.loads(request.content)
        return _stream(_message("claude-opus-5-5"))

    result = await _anthropic(handler).generate(_request(), "claude-opus-5-5")
    body = seen["body"]
    assert seen["url"].endswith("/v1/messages")
    assert body["stream"] is True  # long answers stream instead of holding one HTTP request open
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert body["fallbacks"] == "default"
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 4000 + 2000  # the answer's budget plus room to think at effort low
    assert body["system"] == "You are the Finance Director."
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "thinking" not in body  # always on for this model; controlled with effort
    assert parse_output(o.FinanceReview, result.text).summary == "ok"
    assert (result.input_tokens, result.output_tokens, result.provider) == (120, 45, "anthropic")


def test_anthropic_room_to_think():
    provider = AnthropicProvider(Settings(anthropic_api_key="k"))
    request = LLMRequest(system="s", prompt="p", max_tokens=8000, effort="high")
    assert provider.output_budget(request, "claude-opus-5-5") == 8000 + 12000
    assert provider.output_budget(LLMRequest(system="s", prompt="p", max_tokens=8000), "claude-haiku-5-5") == 14000
    assert provider.output_budget(LLMRequest(system="s", prompt="p", max_tokens=60000, effort="max"),
                                  "claude-opus-5-5") == 64000
    assert provider.output_budget(request, "claude-haiku-4-5") == 8000  # thinks only when asked to


async def test_anthropic_haiku_has_no_fallbacks():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        return _stream(_message("claude-haiku-5-5"))

    await _anthropic(handler).generate(_request(), "claude-haiku-5-5")
    assert "fallbacks" not in seen["body"] and "server-side-fallback" not in seen["beta"]
    assert seen["body"]["output_config"]["effort"] == "low"


async def test_anthropic_reply_served_by_a_fallback_model():
    reply = json.dumps(REVIEW)
    message = _message("claude-opus-5-5", content=[
        {"type": "text", "text": reply[:20]},
        {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"},
         "trigger": {"type": "refusal", "category": "cyber"}},
        {"type": "text", "text": reply[20:]},
    ])
    result = await _anthropic(lambda r: _stream(message)).generate(_request(), "claude-opus-5-5")
    assert result.model == "claude-opus-5"  # billed at the serving model's price
    assert parse_output(o.FinanceReview, result.text).summary == "ok"  # it continued the partial answer


async def test_anthropic_refusal_and_errors():
    refusal = _anthropic(lambda r: _stream(_message(
        "claude-opus-5-5", stop_reason="refusal", text="",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "x"})))
    with pytest.raises(ModelRefusal, match="cyber"):
        await refusal.generate(_request(), "claude-opus-5-5")

    overloaded = _anthropic(lambda r: httpx2.Response(
        529, json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}))
    with pytest.raises(ProviderError):
        await overloaded.generate(_request(), "claude-opus-5-5")

    truncated = _anthropic(lambda r: _stream(_message("claude-opus-5-5", stop_reason="max_tokens")))
    with pytest.raises(ProviderError, match="truncated") as cut_off:
        await truncated.generate(_request(), "claude-opus-5-5")
    assert cut_off.value.billed == (120, 45, "claude-opus-5-5")  # still charged: the gateway records it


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


# --- Free-key providers: Gemini and Groq through their OpenAI-compatible endpoints ---------------------------------


def _completion(content: str = json.dumps(REVIEW), model: str = "m") -> dict:
    return {"id": "c1", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content, "refusal": None}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}}


def _free(preset: str, handler, **settings) -> OpenAIProvider:
    key = {"gemini": "gemini_api_key", "groq": "groq_api_key"}[preset]
    return OpenAIProvider(Settings(**{key: "free-key"}, ai_rate_limit_wait_seconds=0, **settings), preset=preset,
                          max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))


@pytest.mark.parametrize(("preset", "url"), [
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"),
    ("groq", "https://api.groq.com/openai/v1/chat/completions"),
])
async def test_free_key_presets_call_their_endpoint(preset, url):
    seen = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=_completion(model="served-model"))

    provider = _free(preset, handler)
    assert provider.is_configured() and provider.name == preset
    assert not OpenAIProvider(Settings(), preset=preset).is_configured()  # no key, not used
    result = await provider.generate(_request(), "some-model")
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == url and seen[0].headers["authorization"] == "Bearer free-key"
    assert body["max_tokens"] == 4000 and body["response_format"]["type"] == "json_schema"
    assert result.provider == preset and parse_output(o.FinanceReview, result.text).summary == "ok"


async def test_a_schema_the_server_rejects_falls_back_to_json_mode():
    bodies = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if body["response_format"]["type"] == "json_schema":
            return httpx2.Response(400, json={"error": {"message": "response_format json_schema not supported"}})
        return httpx2.Response(200, json=_completion("```json\n" + json.dumps(REVIEW) + "\n```"))

    provider = _free("groq", handler)
    result = await provider.generate(_request(), "openai/gpt-oss-20b")
    assert [b["response_format"]["type"] for b in bodies] == ["json_schema", "json_object"]
    prompt = bodies[1]["messages"][1]["content"]
    assert "JSON Schema" in prompt and '"forecast_basis"' in prompt
    assert parse_output(o.FinanceReview, result.text).forecast_next_cycle_gbp == 0.5
    # The model is remembered: the next request goes straight to JSON mode.
    await provider.generate(_request(), "openai/gpt-oss-20b")
    assert [b["response_format"]["type"] for b in bodies] == ["json_schema", "json_object", "json_object"]


async def test_rate_limits_wait_once_then_give_way():
    calls = []

    def limited_once(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx2.Response(429, json={"error": {"message": "Resource exhausted"}})
        return httpx2.Response(200, json=_completion())

    result = await _free("gemini", limited_once).generate(_request(), "gemini-flash-latest")
    assert len(calls) == 2 and result.output_tokens == 20

    def always_limited(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, json={"error": {"message": "Resource exhausted"}})

    with pytest.raises(ProviderError, match="rate limited"):
        await _free("gemini", always_limited).generate(_request(), "gemini-flash-latest")


def test_free_key_providers_are_free_only_while_on_the_free_tier():
    from app.ai.pricing import price_for
    from app.ai.types import UnpricedModel

    assert price_for(Settings(), "groq", "openai/gpt-oss-120b") == (0.0, 0.0)
    assert price_for(Settings(), "gemini", "gemini-flash-latest") == (0.0, 0.0)
    with pytest.raises(UnpricedModel):
        price_for(Settings(ai_free_tier=False), "gemini", "gemini-flash-latest")
    paid = Settings(ai_free_tier=False, model_prices_json='{"gemini:gemini-flash-latest": [0.3, 2.5]}')
    assert price_for(paid, "gemini", "gemini-flash-latest") == (0.3, 2.5)


def test_auto_routes_use_the_keys_that_are_set():
    from app.ai.gateway import AIGateway, parse_route

    nothing = AIGateway(Settings(ai_route_strategic="auto", ai_route_economy="auto"))
    assert nothing.route_for("strategic") == [("mock", "mock-strategic")] and nothing.simulation_mode()
    free = AIGateway(Settings(ai_route_strategic="auto", ai_route_economy="AUTO", gemini_api_key="g",
                              groq_api_key="q"))
    assert free.route_for("strategic") == [("gemini", "gemini-flash-latest"), ("groq", "openai/gpt-oss-120b"),
                                           # when every strong model is busy, the lighter ones
                                           ("gemini", "gemini-flash-lite-latest"), ("groq", "openai/gpt-oss-20b")]
    assert free.route_for("economy") == [("gemini", "gemini-flash-lite-latest"), ("groq", "openai/gpt-oss-20b")]
    assert not free.simulation_mode()
    paid_first = AIGateway(Settings(anthropic_api_key="a", groq_api_key="q"))
    assert paid_first.route_for("economy") == [("mock", "mock-economy")]  # explicit routes still win
    assert paid_first.route_for("economy", "auto") == [("anthropic", "claude-haiku-5-5"),
                                                       ("groq", "openai/gpt-oss-20b")]
    assert parse_route("auto") == []  # accepted as an agent's or company's route
