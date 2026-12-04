"""A small Stripe REST client for the revenue phase: the account's identity, Products, Prices and Payment Links to
sell with, and the Checkout Sessions, Refunds and Disputes that revenue is read from. The key never appears in
errors or logs.

Requests are form-encoded as Stripe's API expects. Every create carries an idempotency key derived from ACOS's own
record, so a retried task never creates a second product, price or link.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import get_settings

# Tests (and local demos) can route every client to a fake Stripe app instead of the network.
_transport_override: httpx.AsyncBaseTransport | None = None

KEY_RE = re.compile(r"^(sk|rk)_(test|live)_[A-Za-z0-9]{10,250}$")
MAX_LIST_ITEMS = 10_000


def use_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport_override
    _transport_override = transport


def key_mode(key: str) -> str | None:
    """'test' or 'live' for a secret or restricted key; None for anything else (e.g. a publishable key)."""
    match = KEY_RE.match(key)
    return match.group(2) if match else None


class StripeError(Exception):
    """A Stripe API failure. ``retryable`` is true for outages and rate limits."""

    def __init__(self, message: str, status: int = 0, retryable: bool = False, code: str = ""):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.code = code


def encode(params: dict[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    """Stripe's form encoding: nested objects as ``a[b]=v`` and lists as ``a[0][b]=v``; None is left out."""
    pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if value is None:
            continue
        if isinstance(value, dict):
            pairs.extend(encode(value, name))
        elif isinstance(value, list | tuple):
            for index, item in enumerate(value):
                if isinstance(item, dict):
                    pairs.extend(encode(item, f"{name}[{index}]"))
                else:
                    pairs.append((f"{name}[{index}]", _scalar(item)))
        else:
            pairs.append((name, _scalar(value)))
    return pairs


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _explain(status: int, error: dict[str, Any], method: str, path: str) -> str:
    where = f"{method} {path.split('?')[0]}"
    message = str(error.get("message") or "")[:300]
    if status == 401:
        return f"Stripe rejected the key (401) on {where}. Reconnect Stripe under Integrations."
    if status == 403:
        return (f"The Stripe key is not allowed to do this ({where}): {message} Give the restricted key the "
                "permission named there, or see docs/REVENUE.md for the full list.")
    if status == 429:
        return f"Stripe's rate limit was reached on {where}; will retry."
    return f"Stripe error on {where} ({status}): {message or 'no details'}"


class Stripe:
    def __init__(self, key: str, api_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        settings = get_settings()
        self._client = httpx.AsyncClient(
            base_url=(api_url or settings.stripe_api_url).rstrip("/"),
            timeout=settings.stripe_timeout_seconds,
            transport=transport or _transport_override,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "acos/0.7"},
        )

    async def __aenter__(self) -> Stripe:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, *, data: dict[str, Any] | None = None,
                    params: dict[str, Any] | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        try:
            response = await self._client.request(
                method, path, params=encode(params or {}), data=dict(encode(data)) if data is not None else None,
                headers=headers)
        except httpx.HTTPError as exc:
            raise StripeError(f"Could not reach Stripe ({type(exc).__name__})", retryable=True) from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200 and isinstance(body, dict):
            return body
        error = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        status = response.status_code
        retryable = status == 429 or status >= 500 or error.get("code") == "rate_limit"
        raise StripeError(_explain(status, error, method, path), status=status, retryable=retryable,
                          code=str(error.get("code") or ""))

    async def list_all(self, path: str, params: dict[str, Any] | None = None,
                       max_items: int = MAX_LIST_ITEMS) -> AsyncIterator[dict[str, Any]]:
        """Every object of a list endpoint, newest first, following ``has_more`` with ``starting_after``."""
        query = {**(params or {}), "limit": 100}
        seen = 0
        while True:
            page = await self._call("GET", path, params=query)
            items = [item for item in page.get("data") or [] if isinstance(item, dict)]
            for item in items:
                yield item
                seen += 1
                if seen >= max_items:
                    return
            if not page.get("has_more") or not items:
                return
            query["starting_after"] = items[-1]["id"]

    # --- the account ------------------------------------------------------------------------------

    async def account(self) -> dict[str, Any] | None:
        """The account's details, or None when a restricted key may not read them (that is not needed)."""
        try:
            return await self._call("GET", "/v1/account")
        except StripeError as exc:
            if exc.status in (403, 404):
                return None
            raise

    async def missing_read_access(self) -> list[str]:
        """What the key cannot read among the lists revenue comes from (an empty list means all is well)."""
        missing = []
        for path, name in (("/v1/checkout/sessions", "Checkout Sessions"), ("/v1/refunds", "Refunds"),
                           ("/v1/disputes", "Disputes")):
            try:
                await self._call("GET", path, params={"limit": 1})
            except StripeError as exc:
                if exc.status != 403:
                    raise
                missing.append(name)
        return missing

    # --- selling ----------------------------------------------------------------------------------

    async def create_product(self, *, name: str, description: str, metadata: dict[str, str],
                             idempotency_key: str) -> dict[str, Any]:
        data = {"name": name, "description": description or None, "metadata": metadata}
        return await self._call("POST", "/v1/products", data=data, idempotency_key=idempotency_key)

    async def create_price(self, *, product: str, unit_amount: int, currency: str, metadata: dict[str, str],
                           idempotency_key: str) -> dict[str, Any]:
        data = {"product": product, "unit_amount": unit_amount, "currency": currency.lower(), "metadata": metadata}
        return await self._call("POST", "/v1/prices", data=data, idempotency_key=idempotency_key)

    async def create_payment_link(self, *, price: str, redirect_url: str | None, metadata: dict[str, str],
                                  idempotency_key: str) -> dict[str, Any]:
        """A link to Stripe's hosted checkout for one unit of ``price``. After paying, buyers are sent to
        ``redirect_url`` (or shown Stripe's own confirmation page when there is none)."""
        data = {
            "line_items": [{"price": price, "quantity": 1}],
            "after_completion": ({"type": "redirect", "redirect": {"url": redirect_url}} if redirect_url
                                 else {"type": "hosted_confirmation"}),
            "metadata": metadata,
            "payment_intent_data": {"metadata": metadata},
        }
        return await self._call("POST", "/v1/payment_links", data=data, idempotency_key=idempotency_key)

    async def set_payment_link_active(self, link_id: str, active: bool) -> dict[str, Any]:
        return await self._call("POST", f"/v1/payment_links/{link_id}", data={"active": active})
