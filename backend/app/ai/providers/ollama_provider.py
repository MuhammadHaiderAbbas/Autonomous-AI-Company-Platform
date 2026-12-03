"""Ollama adapter for local open-source models (free to run on your own hardware)."""

from __future__ import annotations

import time

import httpx

from app.ai.types import LLMRequest, LLMResult, ProviderError
from app.config import Settings


class OllamaProvider:
    name = "ollama"

    def __init__(self, settings: Settings):
        self._settings = settings

    def is_configured(self) -> bool:
        return bool(self._settings.ollama_base_url)

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        body: dict = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            "options": {"num_predict": request.max_tokens},
        }
        if request.output_schema is not None:
            body["format"] = request.output_schema
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._settings.ai_request_timeout_seconds) as http:
                response = await http.post(f"{self._settings.ollama_base_url.rstrip('/')}/api/chat", json=body)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"ollama request failed: {exc}") from exc
        return LLMResult(
            text=data.get("message", {}).get("content", ""),
            input_tokens=int(data.get("prompt_eval_count") or 0),
            output_tokens=int(data.get("eval_count") or 0),
            provider=self.name,
            model=model,
            stop_reason=data.get("done_reason"),
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5) as http:
                response = await http.get(f"{self._settings.ollama_base_url.rstrip('/')}/api/tags")
                return response.status_code == 200
        except httpx.HTTPError:
            return False
