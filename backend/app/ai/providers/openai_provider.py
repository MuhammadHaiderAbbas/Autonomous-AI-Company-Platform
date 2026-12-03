"""OpenAI and OpenAI-compatible adapters (OpenRouter, Groq, Together, vLLM, LM Studio, ...)."""

from __future__ import annotations

import time

import openai

from app.ai.types import LLMRequest, LLMResult, ModelRefusal, ProviderError
from app.config import Settings


class OpenAIProvider:
    def __init__(self, settings: Settings, *, compatible: bool = False):
        self._settings = settings
        self.compatible = compatible
        self.name = "openai_compatible" if compatible else "openai"
        self._client: openai.AsyncOpenAI | None = None

    def is_configured(self) -> bool:
        if self.compatible:
            return bool(self._settings.openai_compatible_base_url)
        return bool(self._settings.openai_api_key)

    @property
    def client(self) -> openai.AsyncOpenAI:
        if self._client is None:
            if self.compatible:
                self._client = openai.AsyncOpenAI(
                    base_url=self._settings.openai_compatible_base_url,
                    api_key=self._settings.openai_compatible_api_key or "not-needed",
                    timeout=self._settings.ai_request_timeout_seconds,
                )
            else:
                self._client = openai.AsyncOpenAI(
                    api_key=self._settings.openai_api_key, timeout=self._settings.ai_request_timeout_seconds
                )
        return self._client

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        kwargs: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
        }
        # OpenAI's newer models take max_completion_tokens; most compatible servers still use max_tokens.
        kwargs["max_tokens" if self.compatible else "max_completion_tokens"] = request.max_tokens
        if request.output_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": request.output_schema, "strict": True},
            }

        started = time.monotonic()
        try:
            response = await self.client.chat.completions.create(**kwargs)
        except openai.APIStatusError as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}") from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"connection error: {exc}") from exc
        except openai.OpenAIError as exc:
            raise ProviderError(str(exc)) from exc
        latency_ms = int((time.monotonic() - started) * 1000)

        choice = response.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ModelRefusal(f"model declined the request: {choice.message.refusal}")
        if choice.finish_reason == "length":
            raise ProviderError("response truncated at max tokens")
        usage = response.usage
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
