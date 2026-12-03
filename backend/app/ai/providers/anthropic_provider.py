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

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        output_config: dict = {}
        if request.effort and model.startswith(_EFFORT_PREFIXES):
            output_config["effort"] = request.effort
        if request.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.output_schema}

        kwargs: dict = {
            "model": model,
            "max_tokens": request.max_tokens,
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
            response = await self.client.beta.messages.create(**kwargs)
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

        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None) if response.stop_details else None
            raise ModelRefusal(f"model declined the request (category: {category})")
        if response.stop_reason == "max_tokens":
            raise ProviderError("response truncated at max_tokens")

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
