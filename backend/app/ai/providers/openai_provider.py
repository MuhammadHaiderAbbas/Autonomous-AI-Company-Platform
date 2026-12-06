"""OpenAI and OpenAI-compatible adapters.

* ``openai``: OpenAI's own API.
* ``gemini``: Google AI Studio's OpenAI-compatible endpoint, with a free API key (GEMINI_API_KEY).
* ``groq``: Groq's OpenAI-compatible API, with a free API key (GROQ_API_KEY).
* ``openai_compatible``: any other OpenAI-compatible server (OpenRouter, Together, vLLM, LM Studio, ...).

Structured output is asked for with a strict JSON schema. Some compatible servers reject parts of such a schema; when
one answers 400 to it, the request is sent again in JSON mode, with the schema in the prompt, and the engine still
validates the reply against the schema. When a provider says "too many requests" (free tiers allow only a few a
minute), the request waits once and tries again, then gives way to the next model in the route.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import openai

from app.ai.types import LLMRequest, LLMResult, ModelRefusal, ProviderError
from app.config import Settings

log = logging.getLogger("acos.ai")


@dataclass(frozen=True)
class Preset:
    base_url: str | None
    key_setting: str
    max_tokens_param: str  # OpenAI's newer models take max_completion_tokens; most compatible servers max_tokens


PRESETS: dict[str, Preset] = {
    "openai": Preset(None, "openai_api_key", "max_completion_tokens"),
    "gemini": Preset("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini_api_key", "max_tokens"),
    "groq": Preset("https://api.groq.com/openai/v1", "groq_api_key", "max_tokens"),
    "openai_compatible": Preset(None, "openai_compatible_api_key", "max_tokens"),
}
FREE_KEY_PROVIDERS = ("gemini", "groq")


def json_mode_prompt(request: LLMRequest) -> str:
    return (f"{request.prompt}\n\nReply with only a JSON object (no prose, no code fence) that matches this JSON "
            f"Schema:\n{json.dumps(request.output_schema, separators=(',', ':'))}")


class OpenAIProvider:
    def __init__(self, settings: Settings, *, compatible: bool = False, preset: str | None = None,
                 http_client: Any = None, max_retries: int = 2):
        self._settings = settings
        self._http_client, self._max_retries = http_client, max_retries  # tests pass a fake transport
        self.name = preset or ("openai_compatible" if compatible else "openai")
        if self.name not in PRESETS:
            raise ValueError(f"Unknown OpenAI-compatible preset '{self.name}'")
        self.preset = PRESETS[self.name]
        self.compatible = self.name != "openai"
        self._client: openai.AsyncOpenAI | None = None
        self._json_mode_only: set[str] = set()  # models that refused a strict schema: use JSON mode straight away

    @property
    def _base_url(self) -> str | None:
        if self.name == "openai_compatible":
            return self._settings.openai_compatible_base_url
        return self.preset.base_url

    @property
    def _api_key(self) -> str | None:
        return getattr(self._settings, self.preset.key_setting)

    def is_configured(self) -> bool:
        if self.name == "openai_compatible":
            return bool(self._settings.openai_compatible_base_url)
        return bool(self._api_key)

    @property
    def client(self) -> openai.AsyncOpenAI:
        if self._client is None:
            self._client = openai.AsyncOpenAI(
                base_url=self._base_url,
                api_key=self._api_key or "not-needed",
                timeout=self._settings.ai_request_timeout_seconds,
                max_retries=self._max_retries,
                http_client=self._http_client,
            )
        return self._client

    def _kwargs(self, request: LLMRequest, model: str, json_mode: bool) -> dict:
        kwargs: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": json_mode_prompt(request) if json_mode else request.prompt},
            ],
            self.preset.max_tokens_param: request.max_tokens,
        }
        if request.output_schema is not None:
            kwargs["response_format"] = {"type": "json_object"} if json_mode else {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": request.output_schema, "strict": True},
            }
        return kwargs

    async def _create(self, kwargs: dict):  # noqa: ANN202 - openai's ChatCompletion
        try:
            return await self.client.chat.completions.create(**kwargs)
        except openai.RateLimitError:
            wait = self._settings.ai_rate_limit_wait_seconds
            log.warning("%s: rate limited on %s; waiting %ss before one more try", self.name, kwargs["model"], wait)
            await asyncio.sleep(wait)
            return await self.client.chat.completions.create(**kwargs)

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        json_mode = model in self._json_mode_only
        started = time.monotonic()
        try:
            try:
                response = await self._create(self._kwargs(request, model, json_mode))
            except openai.BadRequestError as exc:
                if request.output_schema is None or json_mode or not self.compatible:
                    raise
                log.warning("%s:%s refused the strict schema (%s); using JSON mode", self.name, model, exc.message)
                self._json_mode_only.add(model)
                response = await self._create(self._kwargs(request, model, True))
        except openai.RateLimitError as exc:
            raise ProviderError(f"rate limited (HTTP 429) after waiting: {exc.message}") from exc
        except openai.APIStatusError as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}") from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"connection error: {exc}") from exc
        except openai.OpenAIError as exc:
            raise ProviderError(str(exc)) from exc
        latency_ms = int((time.monotonic() - started) * 1000)

        if not response.choices:
            raise ProviderError("the model returned no answer")
        choice = response.choices[0]
        usage = response.usage
        billed = (usage.prompt_tokens, usage.completion_tokens, response.model or model) if usage else None
        if getattr(choice.message, "refusal", None):
            raise ModelRefusal(f"model declined the request: {choice.message.refusal}", billed=billed)
        if choice.finish_reason == "length":
            raise ProviderError("response truncated at max tokens", billed=billed)
        return LLMResult(
            text=choice.message.content or "",
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            provider=self.name,
            model=response.model or model,
            stop_reason=choice.finish_reason,
            latency_ms=latency_ms,
        )

    async def health_check(self) -> bool:
        if not self.is_configured():
            return False
        try:
            await self.client.models.list()
            return True
        except openai.OpenAIError:
            return False
