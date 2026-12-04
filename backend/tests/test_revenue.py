"""Revenue phase against a fake Stripe: connecting a key, the Finance Director's offer, the owner's approval, the
Payment Link and the republished page, revenue read back from Stripe (payments, refunds, disputes), test mode kept
apart, stopping, and isolation between owners."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.db import Scope, new_session
from app.launch import guard
from app.launch.site import render_site
from app.models import Integration, Offer, Payment, PaymentAdjustment
from app.revenue.ledger import format_money, to_major, to_minor
from app.revenue.offers import checked_id, checked_url, thanks_url
from app.revenue.stripe import encode, key_mode
from app.revenue.sync import sync_company
from tests.conftest import make_worker, register
from tests.test_build import _get, _pending
from tests.test_launch import CONTACT, _live_launch


@pytest.fixture(autouse=True)
def fresh_limits():
    guard.limiter.reset()
    yield
    guard.limiter.reset()


async def _connect_stripe(client, owner, key):
    return await client.put("/integrations/stripe", headers=owner, json={"key": key})


async def _selling(client, owner, fake_github, fake_stripe_state, *, mode="test", amount=None, **settings):
    """A live landing page with an approved offer on sale. Returns (company id, launch, offer, key)."""
    cid, launch = await _live_launch(client, owner, **settings)
    key = fake_stripe_state.add_key(mode)
    assert (await _connect_stripe(client, owner, key)).status_code == 200
    r = await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    assert r.status_code == 201, r.text
    worker = make_worker()
    await worker.drain()
    approval = (await _pending(client, owner, cid))[0]
    body = {"amount": str(amount)} if amount is not None else {}
    r = await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json=body)
    assert r.status_code == 200, r.text
    await worker.drain()
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    offer = revenue["offers"][0]
    assert offer["status"] == "live", offer
    return cid, launch, offer, key


def _page(fake_github, launch) -> dict[str, bytes]:
    site = fake_github.repos[launch["repo_full_name"]]
    return fake_github.files(site.refs["main"])


# --- units ---------------------------------------------------------------------------------------------


def test_stripe_form_encoding_and_keys():
    assert encode({"line_items": [{"price": "price_1", "quantity": 1}], "metadata": {"a": "b"}, "x": None,
                   "active": False, "after_completion": {"type": "redirect", "redirect": {"url": "https://e.x/t"}}}) \
        == [("line_items[0][price]", "price_1"), ("line_items[0][quantity]", "1"), ("metadata[a]", "b"),
            ("active", "false"), ("after_completion[type]", "redirect"),
            ("after_completion[redirect][url]", "https://e.x/t")]
    assert encode({"created": {"gte": 5}, "expand": ["a", "b"]}) == [("created[gte]", "5"), ("expand[0]", "a"),
                                                                    ("expand[1]", "b")]
    assert key_mode("rk_test_" + "a" * 24) == "test" and key_mode("sk_live_" + "b" * 24) == "live"
    for bad in ("pk_test_" + "a" * 24, "rk_test_short", "rk_prod_" + "a" * 24, "sk_test_" + "a" * 20 + "!"):
        assert key_mode(bad) is None


def test_money_and_checks():
    assert to_minor(Decimal("19.99"), "gbp") == 1999 and to_minor(Decimal("500"), "jpy") == 500
    assert str(to_major(1999, "gbp")) == "19.99" and format_money(250000, "gbp") == "£2,500.00"
    assert format_money(1234, "chf") == "12.34 CHF"
    assert checked_id("plink_1Ab", "plink") == "plink_1Ab"
    for bad in ("plink_../x", "price_1", "plink_a/b", "", None):
        with pytest.raises(ValueError):
            checked_id(bad, "plink")
    assert checked_url("https://buy.stripe.com/test_abc") == "https://buy.stripe.com/test_abc"
    for bad in ("javascript:alert(1)", "https://x/\"><script>", "ftp://x/y", "https:///nohost"):
        with pytest.raises(ValueError):
            checked_url(bad)
    assert thanks_url("https://o.github.io/p-site/") == "https://o.github.io/p-site/thanks.html"
    assert thanks_url(None) is None and thanks_url("javascript:x") is None


def test_landing_page_shows_an_offer_safely():
    copy = {"headline": "H", "subheadline": "S", "pricing_note": "Planned: £9/month", "cta_label": "Join",
            "benefits": [], "faq": [], "how_it_works": ["one"]}
    evil = '<script>alert(1)</script>'
    offer = {"name": f"Founder {evil}", "description": f"Gets {evil}\n\nSecond", "button_label": "Back it",
             "price": "£25.00", "url": "https://buy.stripe.com/test_1?a=1&b=2", "livemode": False}
    files = render_site(copy, product_name="P", company_name="C", contact_email=CONTACT,
                        api_base="https://acos.example.com", site_key="k" * 32, offer=offer)
    page = files["index.html"]
    assert "<script>alert" not in page and page.count("<script") == 1
    assert 'href="https://buy.stripe.com/test_1?a=1&amp;b=2"' in page and 'id="buy"' in page
    assert "£25.00" in page and "Back it" in page and "Test mode" in page and 'href="#buy"' in page
    assert "Planned: £9/month" not in page  # the plan gives way to the real price
    assert "form-action 'none'" in page and "connect-src https://acos.example.com;" in page  # CSP unchanged
    assert "Stripe" in files["privacy.html"] and "Payments" in files["privacy.html"]
    assert "Thank you" in files["thanks.html"] and CONTACT in files["thanks.html"]
    live = render_site(copy, product_name="P", company_name="C", contact_email=CONTACT, api_base="https://a.example",
                       site_key="k" * 32, app_live=True, offer={**offer, "livemode": True})
    assert "Test mode" not in live["index.html"] and "Free while in early access" not in live["index.html"]
    plain = render_site(copy, product_name="P", company_name="C", contact_email=CONTACT, api_base="https://a.example",
                        site_key="k" * 32)
    assert "thanks.html" not in plain and 'id="buy"' not in plain["index.html"]
    assert "Planned: £9/month" in plain["index.html"] and "Payments" not in plain["privacy.html"]


# --- connecting Stripe -----------------------------------------------------------------------------------


async def test_connecting_a_stripe_key(client, fake_stripe_state):
    owner = await register(client)
    assert (await _get(client, owner, "/integrations/stripe"))["connected"] is False
    r = await _connect_stripe(client, owner, "pk_test_" + "a" * 30)
    assert r.status_code == 422 and "publishable" in r.json()["detail"]
    r = await _connect_stripe(client, owner, "whsec_" + "a" * 30)
    assert r.status_code == 422
    r = await _connect_stripe(client, owner, "rk_test_" + "a" * 30)  # well formed, but Stripe does not know it
    assert r.status_code == 422 and "rejected" in r.json()["detail"]

    limited = fake_stripe_state.add_key("test", deny={"checkout_sessions", "account"})
    r = await _connect_stripe(client, owner, limited)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["connected"] and out["mode"] == "test" and out["account_name"] == "Stripe account"
    assert any("Checkout Sessions" in w for w in out["warnings"])
    assert limited not in r.text and out["token_hint"] and len(out["token_hint"]) < 12

    secret = fake_stripe_state.add_key("live", restricted=False)
    out = (await _connect_stripe(client, owner, secret)).json()
    assert out["mode"] == "live" and out["account_name"] == "Northwind Shop" and out["warnings"]
    assert any("full secret key" in w for w in out["warnings"])
    status = await _get(client, owner, "/integrations/stripe")
    assert status["mode"] == "live" and secret not in str(status)
    async with new_session(Scope(system=True)) as s:  # stored encrypted, without the account's email address
        row = (await s.execute(select(Integration).where(Integration.provider == "stripe"))).scalars().all()[-1]
        assert secret not in row.token_ciphertext and "example.com" not in str(row.details) + row.account_login
    assert (await client.delete("/integrations/stripe", headers=owner)).json()["connected"] is False


# --- the whole flow ---------------------------------------------------------------------------------------


async def test_offer_approval_sale_revenue_and_stopping(client, fake_github, fake_stripe_state):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner, max_offer_price=40)
    r = await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    assert r.status_code == 409 and "Stripe" in r.json()["detail"]  # nothing to sell with yet
    key = fake_stripe_state.add_key("test")
    await _connect_stripe(client, owner, key)

    r = await client.post(f"/companies/{cid}/offers", headers=owner,
                          json={"launch_id": launch["id"], "instructions": "Founding supporters only"})
    assert r.status_code == 201 and r.json()["kind"] == "pricing.propose"
    worker = make_worker()
    await worker.drain()
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "paused" and company["pause_reason"] == "awaiting_owner"
    approval = (await _pending(client, owner, cid))[0]
    assert approval["action_type"] == "start_selling" and "£19.00" in approval["title"]
    assert "TEST mode" in approval["description"] and "simulation mode" in approval["description"]
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    offer = revenue["offers"][0]
    assert offer["status"] == "awaiting_approval" and offer["price"] == "19.00" and offer["simulated"]
    assert offer["approval_id"] == approval["id"] and offer["proposal"]["feedback"] == "Founding supporters only"
    assert not fake_stripe_state.of("product")  # nothing exists in Stripe before the owner approves

    r = await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    assert r.status_code == 409  # one proposal at a time
    r = await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json={"amount": "25"})
    assert r.status_code == 200, r.text
    await worker.drain()

    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    offer = revenue["offers"][0]
    assert offer["status"] == "live" and offer["price"] == "25.00" and offer["livemode"] is False
    links = fake_stripe_state.of("payment_link")
    assert len(links) == 1 and offer["payment_link_url"] == links[0]["url"]
    link = links[0]
    price = fake_stripe_state.objects[link["line_items"][0]["price"]]
    assert price["unit_amount"] == 2500 and price["currency"] == "gbp" and link["metadata"]["acos_offer"] == offer["id"]
    assert link["after_completion"]["redirect"]["url"] == launch["site_url"].rstrip("/") + "/thanks.html"
    idempotency = [h for (_, idem), h in fake_stripe_state.idempotency.items() if idem.startswith("acos-offer-")]
    assert len(idempotency) == 3
    files = _page(fake_github, launch)
    assert link["url"].encode() in files["index.html"] and b"25.00" in files["index.html"]
    assert "thanks.html" in files and b"Stripe" in files["privacy.html"]
    assert (await _get(client, owner, f"/companies/{cid}"))["status"] == "idle"

    # Buyers pay on Stripe; only completed, paid sessions of this link count.
    first = fake_stripe_state.complete_checkout(link["id"])
    second = fake_stripe_state.complete_checkout(link["id"])
    fake_stripe_state.complete_checkout(link["id"], paid=False)
    fake_stripe_state.complete_checkout(link["id"], status="open", paid=False)
    other = _other_link(fake_stripe_state)  # the owner's other sales on the same Stripe account
    stranger = fake_stripe_state.complete_checkout(other["id"])
    fake_stripe_state.refund(stranger)
    r = await client.post(f"/companies/{cid}/revenue/sync", headers=owner)
    assert r.status_code == 200 and r.json()["new_payments"] == 2, r.text
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["test"]["gross"] == "50.00" and revenue["test"]["net"] == "50.00"
    assert revenue["live"]["net"] == "0.00" and revenue["live"]["payments"] == 0  # test money is never counted
    assert revenue["offers"][0]["payments"] == 2 and revenue["last_synced_at"]
    assert "buyer@example.com" not in str(revenue)  # customer details stay in Stripe

    # A second sync records nothing twice; refunds and disputes come off, and follow their status changes.
    assert (await _force_sync(cid))["new_payments"] == 0
    fake_stripe_state.refund(first, amount=1000)
    dispute = fake_stripe_state.dispute(second)
    await _force_sync(cid)
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["test"]["payments"] == 2 and revenue["test"]["refunded"] == "10.00"
    assert revenue["test"]["disputed"] == "25.00" and revenue["test"]["net"] == "15.00"
    statuses = {p["status"] for p in revenue["recent_payments"]}
    assert statuses == {"partly refunded", "disputed"}
    dispute["status"] = "won"
    await _force_sync(cid)
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["test"]["net"] == "40.00"
    audit = await _get(client, owner, f"/companies/{cid}/audit")
    assert sum(e["action"] == "revenue.payment" for e in audit) == 2
    assert {"revenue.refund", "revenue.dispute", "offer.live"} <= {e["action"] for e in audit}
    finance = await _get(client, owner, f"/companies/{cid}/finance")
    assert finance["revenue"]["test"]["net"] == "40.00" and finance["revenue"]["live"]["net"] == "0.00"
    overview = await _get(client, owner, "/system/overview")
    assert overview["revenue"] == "0.00" and overview["revenue_test"] == "40.00"

    # Closing the waitlist or disconnecting Stripe must wait until selling stops.
    r = await client.post(f"/companies/{cid}/launches/{launch['id']}/cancel", headers=owner)
    assert r.status_code == 409 and "Stop selling" in r.json()["detail"]
    assert (await client.delete("/integrations/stripe", headers=owner)).status_code == 409

    r = await client.post(f"/companies/{cid}/offers/{offer['id']}/stop", headers=owner)
    assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
    assert fake_stripe_state.objects[link["id"]]["active"] is False  # switched off before anything else
    await worker.drain()
    files = _page(fake_github, launch)
    assert link["url"].encode() not in files["index.html"] and "thanks.html" in files
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["test"]["net"] == "40.00"  # what was sold stays recorded
    fake_stripe_state.refund(second, amount=500)  # and refunds after stopping are still read
    await _force_sync(cid)
    assert (await _get(client, owner, f"/companies/{cid}/revenue"))["test"]["net"] == "35.00"
    assert (await client.post(f"/companies/{cid}/offers/{offer['id']}/stop", headers=owner)).status_code == 409
    assert (await client.post(f"/companies/{cid}/launches/{launch['id']}/cancel", headers=owner)).status_code == 200


def _other_link(state) -> dict:
    product = {"id": state.new_id("prod"), "object": "product", "livemode": False, "name": "Other", "created": 1}
    price = {"id": state.new_id("price"), "object": "price", "livemode": False, "product": product["id"],
             "unit_amount": 9900, "currency": "gbp", "created": 1}
    link = {"id": state.new_id("plink"), "object": "payment_link", "livemode": False, "active": True,
            "url": "https://buy.stripe.test/other", "line_items": [{"price": price["id"], "quantity": 1}],
            "metadata": {}, "after_completion": {"type": "hosted_confirmation"}, "created": 1}
    for obj in (product, price, link):
        state.objects[obj["id"]] = obj
    return link


async def _force_sync(company_id) -> dict:
    async with new_session(Scope(system=True)) as s:  # the dashboard button waits a few seconds between syncs
        await s.execute(text("UPDATE offers SET synced_at = synced_at - interval '1 minute' WHERE company_id = :c"),
                        {"c": company_id})
        await s.commit()
    result = await sync_company(company_id)
    assert "error" not in result, result
    return result


async def test_live_payments_count_and_test_ones_never_do(client, fake_github, fake_stripe_state):
    owner = await register(client)
    cid, launch, offer, key = await _selling(client, owner, fake_github, fake_stripe_state, amount=12)
    link = fake_stripe_state.objects[fake_stripe_state.of("payment_link")[0]["id"]]
    fake_stripe_state.complete_checkout(link["id"])
    link["livemode"] = True  # a live sale on the same link (only possible here, in the fake)
    fake_stripe_state.complete_checkout(link["id"])
    link["livemode"] = False
    async with new_session(Scope(system=True)) as s:
        await s.execute(text("UPDATE offers SET synced_at = NULL WHERE company_id = :c"), {"c": cid})
        await s.commit()
    assert (await sync_company(cid))["new_payments"] == 1  # a test key cannot see live-mode sessions
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["test"]["net"] == "12.00" and revenue["live"]["net"] == "0.00"
    async with new_session(Scope(system=True)) as s:  # payments are only ever inserted by the sync
        payments = (await s.execute(select(Payment).where(Payment.company_id == cid))).scalars().all()
        assert [p.livemode for p in payments] == [False]

    # The worker reads each selling company again once REVENUE_SYNC_SECONDS have passed.
    assert cid not in [str(c) for c in await _due()]
    async with new_session(Scope(system=True)) as s:
        await s.execute(text("UPDATE offers SET synced_at = now() - interval '1 hour' WHERE company_id = :c"),
                        {"c": cid})
        await s.commit()
    assert cid in [str(c) for c in await _due()]
    fake_stripe_state.complete_checkout(link["id"])
    worker = make_worker()
    worker._next_revenue_check = 0
    await worker.sync_revenue()
    assert (await _get(client, owner, f"/companies/{cid}/revenue"))["test"]["payments"] == 2


async def _due() -> list:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import func

    from app.config import get_settings
    from app.revenue.sync import _readable

    now = datetime.now(UTC)
    async with new_session(Scope(system=True)) as s:
        return (await s.execute(
            select(Offer.company_id).where(*_readable(now)).group_by(Offer.company_id)
            .having(func.min(Offer.synced_at) < now - timedelta(seconds=get_settings().revenue_sync_seconds))
        )).scalars().all()


async def test_simulated_offers_cannot_be_sold_with_a_live_key(client, fake_github, fake_stripe_state):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner)
    await _connect_stripe(client, owner, fake_stripe_state.add_key("live"))
    await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    worker = make_worker()
    await worker.drain()
    approval = (await _pending(client, owner, cid))[0]
    assert "LIVE mode" in approval["description"] and "only be sold with a Stripe test key" in approval["description"]
    r = await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json={})
    assert r.status_code == 409 and "test key" in r.json()["detail"]
    assert not fake_stripe_state.of("product")
    assert (await _pending(client, owner, cid))[0]["id"] == approval["id"]  # still waiting for a decision


async def test_price_is_capped_and_rejections_rethink_or_drop(client, fake_github, fake_stripe_state):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner, max_offer_price=10)
    await _connect_stripe(client, owner, fake_stripe_state.add_key("test"))
    await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    worker = make_worker()
    await worker.drain()
    offer = (await _get(client, owner, f"/companies/{cid}/revenue"))["offers"][0]
    assert offer["price"] == "10.00" and offer["proposal"]["capped"] is True
    assert offer["proposal"]["proposed_price"] == "19.00"

    approval = (await _pending(client, owner, cid))[0]
    r = await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json={"amount": "20000"})
    assert r.status_code == 422  # above the hard limit
    r = await client.post(f"/approvals/{approval['id']}/reject", headers=owner, json={"note": "Make it £5"})
    assert r.status_code == 200
    await worker.drain()
    offers = (await _get(client, owner, f"/companies/{cid}/revenue"))["offers"]
    assert [o["status"] for o in offers] == ["awaiting_approval", "rejected"]
    approval = (await _pending(client, owner, cid))[0]
    assert approval["action_type"] == "start_selling"

    r = await client.post(f"/approvals/{approval['id']}/reject", headers=owner, json={})
    assert r.status_code == 200
    company = await _get(client, owner, f"/companies/{cid}")
    assert company["status"] == "idle" and not await _pending(client, owner, cid)
    assert {o["status"] for o in (await _get(client, owner, f"/companies/{cid}/revenue"))["offers"]} == {"rejected"}
    assert not fake_stripe_state.of("payment_link")


async def test_a_new_offer_replaces_the_one_on_sale(client, fake_github, fake_stripe_state):
    owner = await register(client)
    cid, launch, first, _ = await _selling(client, owner, fake_github, fake_stripe_state)
    await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    worker = make_worker()
    await worker.drain()
    approval = (await _pending(client, owner, cid))[0]
    await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json={"amount": "30"})
    await worker.drain()
    offers = {o["id"]: o for o in (await _get(client, owner, f"/companies/{cid}/revenue"))["offers"]}
    assert offers[first["id"]]["status"] == "replaced"
    new = next(o for o in offers.values() if o["id"] != first["id"])
    assert new["status"] == "live" and new["price"] == "30.00"
    links = {link["url"]: link for link in fake_stripe_state.of("payment_link")}
    assert links[first["payment_link_url"]]["active"] is False and links[new["payment_link_url"]]["active"]
    page = _page(fake_github, launch)["index.html"]
    assert new["payment_link_url"].encode() in page and first["payment_link_url"].encode() not in page


async def test_stripe_outages_are_retried_and_permission_problems_are_reported(client, fake_github,
                                                                               fake_stripe_state):
    owner = await register(client)
    cid, launch = await _live_launch(client, owner)
    key = fake_stripe_state.add_key("test", deny={"refunds"})
    out = (await _connect_stripe(client, owner, key)).json()
    assert any("Refunds" in w for w in out["warnings"])
    await client.post(f"/companies/{cid}/offers", headers=owner, json={"launch_id": launch["id"]})
    worker = make_worker()
    await worker.drain()
    approval = (await _pending(client, owner, cid))[0]
    await client.post(f"/approvals/{approval['id']}/approve", headers=owner, json={})
    fake_stripe_state.fail_next = [429, 503]  # Stripe is busy, then briefly down
    await worker.drain()
    offer = (await _get(client, owner, f"/companies/{cid}/revenue"))["offers"][0]
    assert offer["status"] == "live" and len(fake_stripe_state.of("product")) == 1
    tasks = await _get(client, owner, f"/companies/{cid}/tasks")
    create = next(t for t in tasks if t["kind"] == "offer.create")
    assert create["status"] == "succeeded" and create["attempts"] >= 2

    result = await sync_company(cid)
    assert "Refunds" in result["error"] or "permission" in result["error"]
    revenue = await _get(client, owner, f"/companies/{cid}/revenue")
    assert revenue["sync_errors"] and revenue["offers"][0]["sync_error"]
    r = await client.post(f"/companies/{cid}/revenue/sync", headers=owner)
    assert r.status_code == 502 and "REVENUE.md" in r.json()["detail"]


async def test_revenue_is_private_to_its_owner(client, fake_github, fake_stripe_state):
    owner, other = await register(client), await register(client)
    cid, launch, offer, _ = await _selling(client, owner, fake_github, fake_stripe_state)
    fake_stripe_state.complete_checkout(fake_stripe_state.of("payment_link")[0]["id"])
    await _force_sync(cid)
    for path in (f"/companies/{cid}/revenue", f"/companies/{cid}/finance"):
        assert (await client.get(path, headers=other)).status_code == 404
    assert (await client.post(f"/companies/{cid}/offers/{offer['id']}/stop", headers=other)).status_code == 404
    assert (await client.post(f"/companies/{cid}/revenue/sync", headers=other)).status_code == 404
    assert (await _get(client, other, "/system/overview"))["revenue_test"] == "0.00"
    assert await _get(client, other, "/companies") == []
    other_id = uuid.UUID((await _get(client, other, "/auth/me"))["id"])
    async with new_session(Scope(user_id=other_id)) as s:
        assert (await s.execute(select(Offer))).scalars().all() == []
        assert (await s.execute(select(Payment))).scalars().all() == []
        assert (await s.execute(select(PaymentAdjustment))).scalars().all() == []
