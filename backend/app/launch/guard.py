"""Abuse protection for the public landing-page endpoints: request-rate limits, bounded request bodies and
normalised traffic-source labels.

Limits are kept in this process's memory (ACOS runs as one service). They apply per client address and per
landing page; the per-page limits are the real ceiling, because a client address can be spoofed through proxy
headers. Client addresses are only ever held in memory, hashed, for at most the length of a window.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

MAX_KEYS = 50_000


@dataclass(frozen=True)
class Rule:
    limit: int
    window_seconds: float


SIGNUP_PER_CLIENT = Rule(5, 600)
SIGNUP_PER_SITE = Rule(120, 3600)
VISIT_PER_CLIENT = Rule(60, 600)
VISIT_PER_SITE = Rule(5000, 3600)


class RateLimiter:
    """Sliding-window counters keyed by an opaque string, with a bounded number of keys."""

    def __init__(self, max_keys: int = MAX_KEYS):
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._max_keys = max_keys

    def allow(self, key: str, rule: Rule, now: float | None = None) -> float:
        """Record a hit. Returns 0 when allowed, else the seconds until the next hit would be allowed."""
        now = time.monotonic() if now is None else now
        hits = self._hits.get(key)
        if hits is None:
            hits = self._hits[key] = deque()
            while len(self._hits) > self._max_keys:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(key)
        while hits and hits[0] <= now - rule.window_seconds:
            hits.popleft()
        if len(hits) >= rule.limit:
            return max(1.0, hits[0] + rule.window_seconds - now)
        hits.append(now)
        return 0.0

    def reset(self) -> None:
        self._hits.clear()


limiter = RateLimiter()


def client_key(site_key: str, client_host: str | None) -> str:
    return hashlib.sha256(f"{site_key}|{client_host or '?'}".encode()).hexdigest()[:32]


_SOURCE_RE = re.compile(r"[^a-z0-9._-]")


def normalize_source(value: object) -> str:
    """A short, safe label for where a visitor came from ('direct', 'hn', 'news.ycombinator.com', ...)."""
    text = _SOURCE_RE.sub("", str(value or "").strip().lower().removeprefix("www."))[:60].strip(".-_")
    return text or "direct"
