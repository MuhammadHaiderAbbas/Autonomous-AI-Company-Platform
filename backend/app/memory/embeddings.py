"""Embeddings for the company memory: text turned into vectors, so the memories relevant to a task can be found.

* ``local`` (the default) needs no model and no network: a hashed bag of words and word pairs, 384 numbers, built
  in Python. It finds memories that share words with the task. It costs nothing and works offline and in tests.
* ``provider:model`` uses an embedding model through an OpenAI-compatible API, which finds memories by meaning:
  ``gemini:gemini-embedding-001`` (free tier), ``ollama:nomic-embed-text`` (your own machine),
  ``openai:text-embedding-3-small`` or ``openai_compatible:<model>``. Its use is recorded like any model call.

Vectors are normalised, so their dot product is the cosine similarity. Each memory records which embedder made
its vector, and only vectors from the current embedder are compared; when the embedder changes, memories are
embedded again as they are needed.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from app.config import Settings

LOCAL_MODEL = "local-hash-v1"
DIMENSIONS = 384
GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
REMOTE_PROVIDERS = ("openai", "openai_compatible", "gemini", "ollama")

_WORD = re.compile(r"[a-z0-9][a-z0-9+#]*")
_STOP = set("""a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her
here hers him his how i if in into is it its itself just me more most my no nor not now of off on once only or
other our ours out over own same she should so some such than that the their theirs them then there these they
this those through to too under until up very was we were what when where which while who whom why will with
would you your yours also new one get use using used via per vs etc simulated""".split())


def _stem(word: str) -> str:
    """A rough stem so 'monitoring', 'monitored' and 'monitors' meet."""
    for suffix in ("ing", "ers", "ies", "ed", "es", "er", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _features(text: str) -> Counter[str]:
    words = [_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]
    features: Counter[str] = Counter(words)
    for first, second in zip(words, words[1:], strict=False):
        features[f"{first} {second}"] += 0.5
    return features


def local_embed(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for feature, count in _features(text).items():
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % DIMENSIONS
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + math.log(1.0 + count))
    return normalise(vector)


def normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm else vector


def parse(spec: str) -> tuple[str, str]:
    """'local' -> ('local', LOCAL_MODEL); 'gemini:gemini-embedding-001' -> ('gemini', 'gemini-embedding-001')."""
    spec = (spec or "local").strip()
    if spec == "local":
        return "local", LOCAL_MODEL
    provider, _, model = spec.partition(":")
    if provider not in REMOTE_PROVIDERS or not model:
        raise ValueError(f"MEMORY_EMBEDDINGS must be 'local' or one of {', '.join(REMOTE_PROVIDERS)} followed by "
                         f":model, not '{spec}'")
    return provider, model


def model_id(settings: Settings) -> str:
    provider, model = parse(settings.memory_embeddings)
    return LOCAL_MODEL if provider == "local" else f"{provider}:{model}"


def is_local(settings: Settings) -> bool:
    return parse(settings.memory_embeddings)[0] == "local"


def remote_client(settings: Settings, provider: str):  # noqa: ANN201 - openai.AsyncOpenAI
    import openai

    timeout = settings.ai_request_timeout_seconds
    if provider == "openai":
        return openai.AsyncOpenAI(api_key=settings.openai_api_key, timeout=timeout)
    if provider == "gemini":
        return openai.AsyncOpenAI(base_url=GEMINI_OPENAI_URL, api_key=settings.gemini_api_key, timeout=timeout)
    if provider == "ollama":
        return openai.AsyncOpenAI(base_url=settings.ollama_base_url.rstrip("/") + "/v1", api_key="ollama",
                                  timeout=timeout)
    return openai.AsyncOpenAI(base_url=settings.openai_compatible_base_url,
                              api_key=settings.openai_compatible_api_key or "not-needed", timeout=timeout)
