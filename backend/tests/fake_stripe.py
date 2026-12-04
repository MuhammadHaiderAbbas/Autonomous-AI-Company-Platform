"""An in-memory stand-in for the parts of the Stripe API that ACOS uses.

Used by the tests (through ``httpx.ASGITransport``) and for local demos without a Stripe account::

    uv run python -m tests.fake_stripe --port 8766   # then set STRIPE_API_URL=http://127.0.0.1:8766

It follows Stripe's documented behaviour where ACOS depends on it: form-encoded requests, ``{"error": {...}}``
bodies, idempotency keys (the same key replays the first response; reusing it with other parameters is an error),
cursor pagination with ``limit``, ``starting_after`` and ``has_more`` (newest first), test and live mode kept apart
(a test key sees only test-mode objects), and restricted keys that are refused (403) for resources they may not use.

Payment Links are served by the fake itself at ``/pay/<link id>``: a browser can open the "checkout" page and pay
with one click, which completes a Checkout Session and redirects as the link was configured. Tests do the same with
``State.complete_checkout`` and create refunds and disputes with ``State.refund`` and ``State.dispute``.

Keys: ``State.add_key()`` creates one. In the demo server any well-formed key (``sk_test_…``, ``rk_live_…`` …) works.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import itertools
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

KEY_RE = re.compile(r"^(sk|rk)_(test|live)_[A-Za-z0-9]{10,250}$")
RESOURCES = {"/v1/account": "account", "/v1/products": "products", "/v1/prices": "prices",
             "/v1/payment_links": "payment_links", "/v1/checkout/sessions": "checkout_sessions",
             "/v1/refunds": "refunds", "/v1/disputes": "disputes"}


@dataclass
class Key:
    mode: str
    deny: set[str] = field(default_factory=set)  # resources a restricted key may not use


@dataclass
class State:
    checkout_base: str = "https://buy.stripe.test"
    accept_any_key: bool = False
    account: dict[str, Any] = field(default_factory=lambda: {
        "id": "acct_1FakeShop", "object": "account", "settings": {"dashboard": {"display_name": "Northwind Shop"}},
        "email": "owner@example.com"})
    keys: dict[str, Key] = field(default_factory=dict)
    objects: dict[str, dict[str, Any]] = field(default_factory=dict)  # every object by ID
    idempotency: dict[tuple[str, str], tuple[str, dict[str, Any]]] = field(default_factory=dict)
    fail_next: list[int] = field(default_factory=list)  # status codes for the next API calls (e.g. 429, 500)
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    _seq: itertools.count = field(default_factory=lambda: itertools.count(1))

    # --- set-up helpers -------------------------------------------------------------------------------------

    def add_key(self, mode: str = "test", restricted: bool = True, deny: set[str] | None = None) -> str:
        key = f"{'rk' if restricted else 'sk'}_{mode}_{secrets.token_hex(16)}"
        self.keys[key] = Key(mode=mode, deny=set(deny or ()))
        return key

    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._seq):04d}{secrets.token_hex(6)}"

    def of(self, kind: str, livemode: bool | None = None) -> list[dict[str, Any]]:
        return [o for o in self.objects.values() if o["object"] == kind and (livemode is None
                                                                            or o["livemode"] == livemode)]

    def complete_checkout(self, link_id: str, *, paid: bool = True, status: str = "complete", mode: str = "payment",
                          created: int | None = None) -> dict[str, Any]:
        """A buyer completes the link's checkout (what Stripe's hosted page does after a successful payment)."""
        link = self.objects[link_id]
        price = self.objects[link["line_items"][0]["price"]]
        session = {
            "id": self.new_id("cs_test" if not link["livemode"] else "cs_live"), "object": "checkout.session",
            "livemode": link["livemode"], "payment_link": link_id, "mode": mode, "status": status,
            "payment_status": "paid" if paid else "unpaid", "amount_total": price["unit_amount"],
            "currency": price["currency"], "created": created or int(time.time()),
            "payment_intent": self.new_id("pi") if paid else None, "metadata": dict(link["metadata"]),
            "customer_details": {"email": "buyer@example.com", "name": "A Buyer"},
        }
        self.objects[session["id"]] = session
        return session

    def refund(self, session: dict[str, Any], amount: int | None = None, status: str = "succeeded") -> dict:
        return self._adjust("refund", "re", session, amount, status)

    def dispute(self, session: dict[str, Any], amount: int | None = None, status: str = "needs_response") -> dict:
        return self._adjust("dispute", "dp", session, amount, status)

    def _adjust(self, kind: str, prefix: str, session: dict[str, Any], amount: int | None, status: str) -> dict:
        item = {"id": self.new_id(prefix), "object": kind, "livemode": session["livemode"],
                "amount": session["amount_total"] if amount is None else amount, "currency": session["currency"],
                "payment_intent": session["payment_intent"], "status": status, "created": int(time.time())}
        self.objects[item["id"]] = item
        return item


def _error(status: int, message: str, type_: str = "invalid_request_error", code: str | None = None) -> JSONResponse:
    error: dict[str, Any] = {"type": type_, "message": message}
    if code:
        error["code"] = code
    return JSONResponse({"error": error}, status_code=status)


def _metadata(form: dict[str, str], prefix: str = "metadata") -> dict[str, str]:
    pattern = re.compile(re.escape(prefix) + r"\[([^\]]+)\]$")
    return {m.group(1): v for k, v in form.items() if (m := pattern.match(k))}


def create_app(state: State) -> FastAPI:
    app = FastAPI(title="Fake Stripe")

    def authenticate(request: Request, path: str) -> tuple[Key | None, JSONResponse | None]:
        header = request.headers.get("authorization", "")
        key = header.removeprefix("Bearer ").strip()
        config = state.keys.get(key)
        if config is None and state.accept_any_key and KEY_RE.match(key):
            config = state.keys.setdefault(key, Key(mode=KEY_RE.match(key).group(2)))
        if config is None:
            return None, _error(401, f"Invalid API Key provided: {key[:8]}***")
        resource = next((r for p, r in RESOURCES.items() if path == p or path.startswith(p + "/")), None)
        if resource in config.deny:
            return None, _error(403, f"The provided key '{key[:8]}***' does not have the required permissions for "
                                     f"this endpoint on account '{state.account['id']}'.")
        return config, None

    async def form_of(request: Request) -> dict[str, str]:
        if request.method == "GET":
            return dict(request.query_params)
        return dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))

    @app.middleware("http")
    async def stripe_api(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/v1/"):
            return await call_next(request)
        form = await form_of(request)
        state.requests.append((request.method, path, form))
        if state.fail_next:
            status = state.fail_next.pop(0)
            return _error(status, "Simulated failure", type_="api_error" if status >= 500 else "invalid_request_error",
                          code="rate_limit" if status == 429 else None)
        config, failure = authenticate(request, path)
        if failure is not None:
            return failure
        request.state.key = config
        request.state.form = form
        idem = request.headers.get("idempotency-key")
        if request.method == "POST" and idem:
            digest = hashlib.sha256(f"{path}?{sorted(form.items())}".encode()).hexdigest()
            token = request.headers.get("authorization", "")
            seen = state.idempotency.get((token, idem))
            if seen is not None:
                if seen[0] != digest:
                    return _error(400, "Keys for idempotent requests can only be used with the same parameters "
                                       "they were first used with.", type_="idempotency_error")
                return JSONResponse(seen[1], headers={"Idempotent-Replayed": "true"})
            response = await call_next(request)
            if response.status_code == 200:
                body = b"".join([chunk async for chunk in response.body_iterator])
                state.idempotency[(token, idem)] = (digest, json.loads(body))
                return Response(body, status_code=200, media_type="application/json")
            return response
        return await call_next(request)

    def live(request: Request) -> bool:
        return request.state.key.mode == "live"

    def visible(request: Request, obj_id: str, kind: str) -> dict[str, Any] | None:
        obj = state.objects.get(obj_id)
        if obj is None or obj["object"] != kind or obj["livemode"] != live(request):
            return None
        return obj

    def page(request: Request, items: list[dict[str, Any]]) -> dict[str, Any]:
        params = request.state.form
        items = sorted(items, key=lambda o: (o["created"], o["id"]), reverse=True)
        gte = params.get("created[gte]")
        if gte is not None:
            items = [o for o in items if o["created"] >= int(gte)]
        after = params.get("starting_after")
        if after:
            ids = [o["id"] for o in items]
            items = items[ids.index(after) + 1:] if after in ids else []
        limit = max(1, min(100, int(params.get("limit") or 10)))
        return {"object": "list", "url": str(request.url.path), "has_more": len(items) > limit,
                "data": items[:limit]}

    @app.get("/v1/account")
    async def account():
        return state.account

    @app.post("/v1/products")
    async def create_product(request: Request):
        form = request.state.form
        if not form.get("name"):
            return _error(400, "Missing required param: name.", code="parameter_missing")
        product = {"id": state.new_id("prod"), "object": "product", "livemode": live(request), "active": True,
                   "name": form["name"], "description": form.get("description"), "metadata": _metadata(form),
                   "created": int(time.time())}
        state.objects[product["id"]] = product
        return product

    @app.post("/v1/prices")
    async def create_price(request: Request):
        form = request.state.form
        if visible(request, form.get("product", ""), "product") is None:
            return _error(400, f"No such product: '{form.get('product')}'", code="resource_missing")
        amount = form.get("unit_amount", "")
        if not amount.isdigit() or int(amount) < 1 or not re.fullmatch(r"[a-z]{3}", form.get("currency", "")):
            return _error(400, "Invalid unit_amount or currency.", code="parameter_invalid_integer")
        price = {"id": state.new_id("price"), "object": "price", "livemode": live(request), "active": True,
                 "product": form["product"], "unit_amount": int(amount), "currency": form["currency"],
                 "type": "one_time", "metadata": _metadata(form), "created": int(time.time())}
        state.objects[price["id"]] = price
        return price

    @app.post("/v1/payment_links")
    async def create_link(request: Request):
        form = request.state.form
        price = visible(request, form.get("line_items[0][price]", ""), "price")
        if price is None:
            return _error(400, f"No such price: '{form.get('line_items[0][price]')}'", code="resource_missing")
        after = {"type": form.get("after_completion[type]", "hosted_confirmation")}
        if after["type"] == "redirect":
            url = form.get("after_completion[redirect][url]", "")
            if not re.match(r"^https?://", url):
                return _error(400, "Invalid URL: after_completion[redirect][url]", code="url_invalid")
            after["redirect"] = {"url": url}
        link_id = state.new_id("plink")
        link = {"id": link_id, "object": "payment_link", "livemode": live(request), "active": True,
                "url": f"{state.checkout_base.rstrip('/')}/pay/{link_id}", "after_completion": after,
                "line_items": [{"price": price["id"], "quantity": int(form.get("line_items[0][quantity]", 1))}],
                "metadata": _metadata(form),
                "payment_intent_data": {"metadata": _metadata(form, "payment_intent_data[metadata]")},
                "created": int(time.time())}
        state.objects[link_id] = link
        return link

    @app.post("/v1/payment_links/{link_id}")
    async def update_link(link_id: str, request: Request):
        link = visible(request, link_id, "payment_link")
        if link is None:
            return _error(404, f"No such payment_link: '{link_id}'", code="resource_missing")
        if "active" in request.state.form:
            link["active"] = request.state.form["active"] == "true"
        return link

    @app.get("/v1/checkout/sessions")
    async def list_sessions(request: Request):
        params = request.state.form
        items = state.of("checkout.session", live(request))
        if params.get("payment_link"):
            if visible(request, params["payment_link"], "payment_link") is None:
                return _error(400, f"No such payment_link: '{params['payment_link']}'", code="resource_missing")
            items = [s for s in items if s["payment_link"] == params["payment_link"]]
        if params.get("status"):
            items = [s for s in items if s["status"] == params["status"]]
        return page(request, items)

    @app.get("/v1/refunds")
    async def list_refunds(request: Request):
        return page(request, state.of("refund", live(request)))

    @app.get("/v1/disputes")
    async def list_disputes(request: Request):
        return page(request, state.of("dispute", live(request)))

    # --- the hosted pages a buyer sees (demo only) --------------------------------------------------------------

    @app.get("/pay/{link_id}", response_class=HTMLResponse)
    async def checkout_page(link_id: str):
        link = state.objects.get(link_id)
        if link is None or link["object"] != "payment_link":
            return HTMLResponse("<h1>Not found</h1>", status_code=404)
        if not link["active"]:
            return HTMLResponse("<h1>This link is no longer active</h1>", status_code=410)
        price = state.objects[link["line_items"][0]["price"]]
        product = state.objects[price["product"]]
        amount = f"{price['unit_amount'] / 100:.2f} {price['currency'].upper()}"
        mode = "TEST MODE" if not link["livemode"] else "LIVE (fake)"
        return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><title>Fake Stripe checkout</title>
<body style="font:16px system-ui;max-width:480px;margin:40px auto">
<p><strong>Fake Stripe checkout</strong> · {mode}</p><h1>{html.escape(product['name'])}</h1>
<p>{html.escape(product.get('description') or '')}</p><p style="font-size:24px">{amount}</p>
<form method="post"><button style="font-size:18px;padding:10px 20px">Pay {amount}</button></form></body>""")

    @app.post("/pay/{link_id}")
    async def pay(link_id: str):
        link = state.objects.get(link_id)
        if link is None or link["object"] != "payment_link" or not link["active"]:
            return HTMLResponse("<h1>This link is no longer active</h1>", status_code=410)
        state.complete_checkout(link_id)
        after = link["after_completion"]
        if after.get("type") == "redirect":
            return RedirectResponse(after["redirect"]["url"], status_code=303)
        return HTMLResponse("<h1>Thanks for your payment</h1>")

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    print(f"Fake Stripe on http://127.0.0.1:{args.port} - any well-formed key works (e.g. rk_test_ followed by "
          "letters and digits)")
    state = State(checkout_base=f"http://127.0.0.1:{args.port}", accept_any_key=True)
    uvicorn.run(create_app(state), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
