"""Anthropic (Claude) adapter using the official Anthropic Python SDK."""

from __future__ import annotations

import os
import time
from pathlib import Path

import anthropic

from app.ai.types import LLMRequest, LLMResult, ModelRefusal, ProviderError
from app.config import Settings

# Models that accept server-side refusal fallbacks (`fallbacks: "default"`): if the model declines,
# the API re-runs the request on a suitable fallback model inside the same call.
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept output_config.effort.
_EFFORT_PREFIXES = (
    "claude-fable",
    "claude-mythos",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
    "claude-opus-4-6",
    "claude-sonnet-5",
    "claude-sonnet-4-6",
    "claude-haiku-5",
)
# Models that think on every request (adaptive thinking, on by default). Thinking tokens count toward max_tokens,
# so these get room to think on top of the answer's own budget, more at higher effort; without it a hard task can
# spend the whole budget thinking and stop at max_tokens with no answer.
_THINKING_PREFIXES = ("claude-fable", "claude-mythos", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5")
_THINKING_ROOM = {"low": 2_000, "medium": 6_000, "high": 12_000, "xhigh": 24_000, "max": 32_000}
_MAX_OUTPUT = 64_000


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings):
        self._settings = settings
        self._client: anthropic.AsyncAnthropic | None = None

    def is_configured(self) -> bool:
        if self._settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"):
            return True
        if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return True
        # Credentials stored by `ant auth login`.
        return (Path.home() / ".config" / "anthropic").exists()

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            kwargs: dict = {"timeout": self._settings.ai_request_timeout_seconds}
            if self._settings.anthropic_api_key:
                kwargs["api_key"] = self._settings.anthropic_api_key
            self._client = anthropic.AsyncAnthropic(**kwargs)
        return self._client

    def output_budget(self, request: LLMRequest, model: str) -> int:
        """max_tokens sent for this request: the answer's budget plus room to think. The gateway prices it."""
        if not model.startswith(_THINKING_PREFIXES):
            return request.max_tokens
        room = _THINKING_ROOM.get(request.effort or "medium", _THINKING_ROOM["medium"])
        return min(request.max_tokens + room, max(request.max_tokens, _MAX_OUTPUT))

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        output_config: dict = {}
        if request.effort and model.startswith(_EFFORT_PREFIXES):
            output_config["effort"] = request.effort
        if request.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.output_schema}

        kwargs: dict = {
            "model": model,
            "max_tokens": self.output_budget(request, model),
            "system": request.system,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if output_config:
            kwargs["output_config"] = output_config
        if model in _FALLBACK_MODELS:
            kwargs["betas"] = [_FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        started = time.monotonic()
        try:
            # Streamed: a long answer (a build's change set, high effort) can take minutes, longer than a
            # non-streaming HTTP request should be held open. get_final_message() returns the whole reply.
            async with self.client.beta.messages.stream(**kwargs) as stream:
                response = await stream.get_final_message()
        except anthropic.RateLimitError as exc:
            raise ProviderError(f"rate limited after retries: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"connection error: {exc}") from exc
        except anthropic.AnthropicError as exc:
            # Includes missing credentials.
            raise ProviderError(str(exc)) from exc
        latency_ms = int((time.monotonic() - started) * 1000)

        # Declined or cut-off replies are still billed for the tokens used: the gateway records them.
        billed = (response.usage.input_tokens, response.usage.output_tokens, response.model or model)
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None) if response.stop_details else None
            raise ModelRefusal(f"model declined the request (category: {category})", billed=billed)
        if response.stop_reason == "max_tokens":
            raise ProviderError("response truncated at max_tokens", billed=billed)

        # After a mid-stream fallback the fallback model continues the partial text, so the reply is every text
        # block in order (fallback blocks only mark where the model changed).
        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMResult(
            text=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            provider=self.name,
            model=response.model or model,
            stop_reason=response.stop_reason,
            latency_ms=latency_ms,
        )

    async def health_check(self) -> bool:
        if not self.is_configured():
            return False
        try:
            await self.client.models.list(limit=1)
            return True
        except anthropic.AnthropicError:
            return False
