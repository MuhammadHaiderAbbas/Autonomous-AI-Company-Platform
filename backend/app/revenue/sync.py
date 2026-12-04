"""Reading revenue from Stripe. This is the only way a payment enters ACOS: agents cannot record one, and nothing a
visitor's browser sends counts. For each offer ACOS reads the completed, paid Checkout Sessions of its Payment
Link, then the refunds and disputes of those payments, with the owner's key.

It needs no webhook, so it works the same with a server, on a VPS and in serverless mode. The worker runs it every
``REVENUE_SYNC_SECONDS`` for companies that sell something; the owner can also run it from the dashboard.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.audit import audit
from app.config import get_settings
from app.crypto import SecretError, decrypt
from app.db import Scope, new_session
from app.models import Company, Integration, Offer, Payment, PaymentAdjustment
from app.revenue.ledger import format_money
from app.revenue.stripe import Stripe, StripeError

log = logging.getLogger("acos.revenue")

# A Checkout Session can complete up to 24 hours after it was created, so each read goes back a little further.
SESSION_WINDOW = timedelta(hours=25)
# Refunds are read again for a few days, to see a pending refund succeed or fail.
REFUND_OVERLAP = timedelta(days=3)
# Disputes can be opened months after a payment and change status for weeks.
DISPUTE_WINDOW = timedelta(days=180)
# Refunds and disputes of a stopped offer's payments are still read for this long.
KEEP_READING = timedelta(days=180)


def _now() -> datetime:
    return datetime.now(UTC)


def _ts(moment: datetime) -> int:
    return int(moment.timestamp())


def _id(value: Any) -> str | None:
    """An ID from a field that Stripe may return as an ID or as an expanded object."""
    if isinstance(value, dict):
        value = value.get("id")
    return str(value) if value else None


def _when(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), UTC)
    except (TypeError, ValueError, OverflowError):
        return _now()


def _readable(now: datetime):  # noqa: ANN202
    return [Offer.stripe_payment_link_id.is_not(None),
            or_(Offer.status == "live", Offer.stopped_at > now - KEEP_READING)]


async def sync_company(company_id: uuid.UUID) -> dict[str, Any]:
    """Read this company's payments, refunds and disputes from Stripe and record what is new or changed."""
    now = _now()
    async with new_session(Scope(company_id=company_id)) as session:
        offers = (await session.execute(
            select(Offer).where(Offer.company_id == company_id, *_readable(now)).order_by(Offer.created_at)
        )).scalars().all()
        if not offers:
            return {"offers": 0, "new_payments": 0}
        company = await session.get(Company, company_id)
        integration = (await session.execute(
            select(Integration).where(Integration.provider == "stripe", Integration.owner_id == company.owner_id)
        )).scalar_one_or_none()
        error, key = None, None
        if integration is None:
            error = "Stripe is not connected. Connect it under Integrations to keep recording revenue."
        else:
            try:
                key = decrypt(integration.token_ciphertext, bound_to=str(integration.owner_id))
            except SecretError as exc:
                error = str(exc)
        if error:
            for offer in offers:
                offer.sync_error = error
            await session.commit()
            return {"offers": len(offers), "new_payments": 0, "error": error}
        snapshot = [(o.id, o.stripe_payment_link_id, o.status, o.synced_at, o.live_at or o.created_at, o.stopped_at)
                    for o in offers]

    sessions: list[tuple[uuid.UUID, dict[str, Any]]] = []
    try:
        async with Stripe(key) as stripe:
            for offer_id, link_id, status, synced_at, live_at, stopped_at in snapshot:
                if status != "live" and stopped_at and synced_at and synced_at > stopped_at + SESSION_WINDOW:
                    continue  # the link is off and every session it could have had is recorded
                since = (synced_at or live_at) - SESSION_WINDOW
                async for item in stripe.list_all("/v1/checkout/sessions",
                                                  {"payment_link": link_id, "created": {"gte": _ts(since)}}):
                    if (item.get("status") == "complete" and item.get("payment_status") == "paid"
                            and _id(item.get("payment_link")) == link_id and item.get("mode", "payment") == "payment"):
                        sessions.append((offer_id, item))
            refunds_since = min((s[3] or s[4]) for s in snapshot) - REFUND_OVERLAP
            refunds = [r async for r in stripe.list_all("/v1/refunds", {"created": {"gte": _ts(refunds_since)}})]
            disputes_since = max(min(s[4] for s in snapshot), now - DISPUTE_WINDOW) - timedelta(days=1)
            disputes = [d async for d in stripe.list_all("/v1/disputes", {"created": {"gte": _ts(disputes_since)}})]
    except StripeError as exc:
        async with new_session(Scope(company_id=company_id)) as session:
            for offer in (await session.execute(select(Offer).where(Offer.id.in_([s[0] for s in snapshot])))
                          ).scalars().all():
                offer.sync_error = str(exc)
            await session.commit()
        return {"offers": len(snapshot), "new_payments": 0, "error": str(exc)}

    async with new_session(Scope(company_id=company_id)) as session:
        offers_by_id = {o.id: o for o in (await session.execute(
            select(Offer).where(Offer.id.in_([s[0] for s in snapshot])))).scalars().all()}
        new_payments = 0
        for offer_id, item in sessions:
            offer = offers_by_id[offer_id]
            amount, currency = int(item.get("amount_total") or 0), str(item.get("currency") or offer.currency).lower()
            inserted = (await session.execute(
                insert(Payment).values(
                    company_id=company_id, offer_id=offer_id, stripe_session_id=str(item["id"]),
                    stripe_payment_intent_id=_id(item.get("payment_intent")), amount=amount, currency=currency,
                    livemode=bool(item.get("livemode")), paid_at=_when(item.get("created")),
                ).on_conflict_do_nothing(index_elements=["stripe_session_id"]).returning(Payment.id)
            )).scalar_one_or_none()
            if inserted is not None:
                new_payments += 1
                mode = "" if item.get("livemode") else " (test mode)"
                audit(session, action="revenue.payment", company_id=company_id, actor_type="system",
                      actor_name="Stripe", resource_type="offer", resource_id=offer_id,
                      summary=f"Stripe reported a payment of {format_money(amount, currency)} for {offer.name}{mode}",
                      metadata={"amount": amount, "currency": currency, "livemode": bool(item.get("livemode"))})
        await session.flush()
        by_intent = {p.stripe_payment_intent_id: p for p in (await session.execute(
            select(Payment).where(Payment.company_id == company_id, Payment.stripe_payment_intent_id.is_not(None))
        )).scalars().all()}
        changed = 0
        for kind, items in (("refund", refunds), ("dispute", disputes)):
            for item in items:
                payment = by_intent.get(_id(item.get("payment_intent")))
                if payment is None:
                    continue  # another payment on the owner's Stripe account, not one of this company's
                values = {"amount": int(item.get("amount") or 0), "status": str(item.get("status") or "unknown"),
                          "currency": str(item.get("currency") or payment.currency).lower()}
                result = await session.execute(
                    insert(PaymentAdjustment).values(
                        company_id=company_id, payment_id=payment.id, kind=kind, stripe_id=str(item["id"]),
                        occurred_at=_when(item.get("created")), **values,
                    ).on_conflict_do_update(
                        index_elements=["stripe_id"], set_={**values, "updated_at": func.now()},
                        where=(PaymentAdjustment.status != values["status"])
                        | (PaymentAdjustment.amount != values["amount"]),
                    ).returning(PaymentAdjustment.id)
                )
                if result.scalar_one_or_none() is not None:
                    changed += 1
                    audit(session, action=f"revenue.{kind}", company_id=company_id, actor_type="system",
                          actor_name="Stripe", resource_type="payment", resource_id=payment.id,
                          summary=f"Stripe reported a {kind} of {format_money(values['amount'], values['currency'])}"
                                  f" ({values['status'].replace('_', ' ')})",
                          metadata={**values, "stripe_id": str(item["id"])})
        for offer in offers_by_id.values():
            offer.synced_at, offer.sync_error = now, None
        await session.commit()
    return {"offers": len(snapshot), "new_payments": new_payments, "adjustments_changed": changed}


async def sync_due() -> int:
    """Sync every company whose offers were last read longer ago than REVENUE_SYNC_SECONDS. Returns how many."""
    now = _now()
    interval = timedelta(seconds=get_settings().revenue_sync_seconds)
    # Reads only which companies sell something and when they were last synced; each sync is company-scoped.
    async with new_session(Scope(system=True)) as session:
        due = (await session.execute(
            select(Offer.company_id).where(*_readable(now)).group_by(Offer.company_id)
            .having(func.min(func.coalesce(Offer.synced_at, datetime(1970, 1, 1, tzinfo=UTC))) < now - interval)
        )).scalars().all()
    for company_id in due:
        try:
            result = await sync_company(company_id)
            if result.get("error"):
                log.warning("revenue sync for %s: %s", company_id, result["error"])
        except Exception:  # one company's problem must not stop the others
            log.exception("revenue sync failed for %s", company_id)
    return len(due)
