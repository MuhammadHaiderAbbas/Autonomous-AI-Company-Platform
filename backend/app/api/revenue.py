"""Revenue endpoints: the owner's Stripe connection, offers and the revenue read back from Stripe."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.crypto import encrypt, hint
from app.deps import CompanyContext, company_context, get_current_user_id, user_session
from app.models import Approval, Company, Integration, Launch, Offer, Payment
from app.orchestration import revenue as revenue_ops
from app.orchestration.engine import company_settings
from app.revenue.ledger import ledger, to_major
from app.revenue.offers import stripe_integration, stripe_mode
from app.revenue.stripe import Stripe, StripeError, key_mode
from app.revenue.sync import sync_company
from app.schemas import OfferCreate, OfferOut, StripeConnect, StripeOut, TaskOut

integrations = APIRouter(prefix="/integrations", tags=["integrations"])
router = APIRouter(prefix="/companies/{company_id}", tags=["revenue"])

MIN_SYNC_INTERVAL = timedelta(seconds=3)  # a double click should not read twice
REVENUE_NOTE = ("Revenue is what Stripe reports for this company's Payment Links: completed, paid checkouts minus "
                "refunds and disputes. Stripe's fees are not deducted. Test-mode payments are shown apart and never "
                "counted.")


def _stripe_out(row: Any, warnings: list[str] | None = None) -> StripeOut:
    if row is None:
        return StripeOut(connected=False)
    return StripeOut(connected=True, account_name=row.account_login or None, mode=stripe_mode(row),
                     token_hint=row.token_hint, updated_at=row.updated_at, warnings=warnings or [])


def _account_name(account: dict[str, Any] | None) -> str:
    """A name to recognise the account by. The account's email address is not stored."""
    if not account:
        return "Stripe account"
    settings = account.get("settings") or {}
    profile = account.get("business_profile") or {}
    return str((settings.get("dashboard") or {}).get("display_name") or profile.get("name") or account.get("id")
               or "Stripe account")[:255]


@integrations.get("/stripe", response_model=StripeOut)
async def stripe_status(session: AsyncSession = Depends(user_session),
                        user_id: uuid.UUID = Depends(get_current_user_id)):
    return _stripe_out(await stripe_integration(session, user_id))


@integrations.put("/stripe", response_model=StripeOut)
async def connect_stripe(body: StripeConnect, session: AsyncSession = Depends(user_session),
                         user_id: uuid.UUID = Depends(get_current_user_id)):
    """Check the key against Stripe, then store it encrypted. The key is never returned or shown to agents."""
    key = body.key.strip()
    if key.startswith("pk_"):
        raise HTTPException(422, "That is a publishable key. ACOS needs a restricted key (rk_…) or a secret key "
                                 "(sk_…).")
    mode = key_mode(key)
    if mode is None:
        raise HTTPException(422, "That does not look like a Stripe restricted or secret key (rk_test_…, rk_live_…, "
                                 "sk_test_… or sk_live_…).")
    try:
        async with Stripe(key) as stripe:
            missing = await stripe.missing_read_access()
            account = await stripe.account()
    except StripeError as exc:
        if exc.status == 401:
            raise HTTPException(422, "Stripe rejected this key. Check that it is complete and not revoked.") from exc
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not verify the key: {exc}") from exc
    warnings = []
    if missing:
        warnings.append(f"This key cannot read {', '.join(missing)}, so ACOS cannot record revenue. Give it Read "
                        "access to them (see docs/REVENUE.md).")
    if key.startswith("sk_"):
        warnings.append("This is a full secret key. A restricted key with only the permissions listed in "
                        "docs/REVENUE.md is safer.")
    row = await stripe_integration(session, user_id)
    account_id = str((account or {}).get("id") or "")
    selling = (await session.execute(
        select(Offer).where(Offer.status.in_(("creating", "live")))  # row-level security: this owner's companies
    )).scalars().all()
    if selling and row is not None:
        before = row.details or {}
        if before.get("mode") != mode:
            warnings.append(f"Offers on sale were created in {before.get('mode', 'another')} mode. This key cannot "
                            "read their payments: stop them and ask for a new offer.")
        elif account_id and before.get("account_id") and before["account_id"] != account_id:
            warnings.append("Offers on sale were created on another Stripe account. This key cannot read their "
                            "payments: stop them and ask for a new offer.")
    if row is None:
        row = Integration(owner_id=user_id, provider="stripe", account_login="", token_ciphertext="", details={})
        session.add(row)
    row.account_login = _account_name(account)
    row.token_ciphertext = encrypt(key, bound_to=str(user_id))
    row.token_hint = hint(key)
    row.details = {"mode": mode, **({"account_id": account_id} if account_id else {})}
    audit(session, action="integration.connected", company_id=None, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="integration",
          summary=f"Connected Stripe ({mode} mode) as {row.account_login}")
    await session.commit()
    await session.refresh(row)
    return _stripe_out(row, warnings)


@integrations.delete("/stripe", response_model=StripeOut)
async def disconnect_stripe(session: AsyncSession = Depends(user_session),
                            user_id: uuid.UUID = Depends(get_current_user_id)):
    row = await stripe_integration(session, user_id)
    if row is not None:
        selling = (await session.execute(
            select(func.count()).where(Offer.status.in_(("creating", "live")))
        )).scalar_one()
        if selling:
            raise HTTPException(status.HTTP_409_CONFLICT, "Stop selling first (Revenue page of each company): ACOS "
                                                          "needs the key to switch Payment Links off.")
        await session.delete(row)
        audit(session, action="integration.disconnected", company_id=None, actor_type="user", actor_id=user_id,
              actor_name="Owner", resource_type="integration", summary="Disconnected Stripe")
        await session.commit()
    return _stripe_out(None)


# ------------------------------------------------------------------------------------------------- revenue


async def _offers_out(session: AsyncSession, offers: list[Offer]) -> list[OfferOut]:
    ids = [o.id for o in offers]
    approvals = {}
    sums = {}
    if ids:
        for approval in (await session.execute(
            select(Approval).where(Approval.action_type == "start_selling", Approval.status == "pending")
        )).scalars().all():
            approvals[(approval.action_payload or {}).get("offer_id")] = approval.id
        sums = {offer_id: (count, int(total or 0)) for offer_id, count, total in (await session.execute(
            select(Payment.offer_id, func.count(), func.sum(Payment.amount)).where(Payment.offer_id.in_(ids))
            .group_by(Payment.offer_id)
        )).all()}
    out = []
    for offer in offers:
        count, gross = sums.get(offer.id, (0, 0))
        out.append(OfferOut(
            id=offer.id, launch_id=offer.launch_id, product_id=offer.product_id, status=offer.status, name=offer.name,
            description=offer.description, button_label=offer.button_label,
            price=str(to_major(offer.unit_amount, offer.currency)), currency=offer.currency.upper(),
            simulated=offer.simulated, livemode=offer.livemode, payment_link_url=offer.payment_link_url,
            proposal=offer.proposal or {}, approval_id=approvals.get(str(offer.id)), payments=count,
            gross=str(to_major(gross, offer.currency)), synced_at=offer.synced_at, sync_error=offer.sync_error,
            created_at=offer.created_at, live_at=offer.live_at, stopped_at=offer.stopped_at,
        ))
    return out


async def revenue_summary(session: AsyncSession, company: Company) -> dict[str, Any]:
    """Recorded revenue for one company: live-mode totals in its currency, and test-mode totals apart."""
    books = await ledger(session, [company.id])
    currency = company.currency.lower()
    live = next((t for t in books.totals if t.livemode and t.currency == currency), None)
    test = next((t for t in books.totals if not t.livemode and t.currency == currency), None)
    zero = {"currency": currency.upper(), "payments": 0, "gross": "0.00", "refunded": "0.00", "disputed": "0.00",
            "net": "0.00"}
    return {"live": live.as_dict() if live else {**zero, "livemode": True},
            "test": test.as_dict() if test else {**zero, "livemode": False},
            "other": [t.as_dict() for t in books.totals if t.currency != currency],
            "recent_payments": books.payments}


@router.get("/revenue")
async def company_revenue(ctx: CompanyContext = Depends(company_context)) -> dict[str, Any]:
    s, company = ctx.session, ctx.company
    offers = (await s.execute(select(Offer).order_by(Offer.created_at.desc()))).scalars().all()
    integration = await stripe_integration(s, company.owner_id)
    readable = [o for o in offers if o.stripe_payment_link_id]
    synced = [o.synced_at for o in readable if o.synced_at]
    errors = sorted({o.sync_error for o in readable if o.sync_error})
    launches = (await s.execute(
        select(Launch.id, Launch.status, Launch.published_at, Launch.site_url)
    )).all()
    return {
        "currency": company.currency,
        "stripe": {"connected": integration is not None, "mode": stripe_mode(integration),
                   "account_name": integration.account_login if integration else None},
        "max_offer_price": company_settings(company)["max_offer_price"],
        **await revenue_summary(s, company),
        "offers": [o.model_dump(mode="json") for o in await _offers_out(s, list(offers))],
        "launches": [{"id": str(i), "status": st, "live": bool(p) and st != "cancelled", "site_url": u}
                     for i, st, p, u in launches],
        "last_synced_at": min(synced).isoformat() if synced and len(synced) == len(readable) else None,
        "sync_errors": errors,
        "note": REVENUE_NOTE,
    }


@router.post("/revenue/sync")
async def sync_now(ctx: CompanyContext = Depends(company_context)) -> dict[str, Any]:
    """Read new payments, refunds and disputes from Stripe now (the worker also does this regularly)."""
    latest = (await ctx.session.execute(
        select(func.min(Offer.synced_at)).where(Offer.stripe_payment_link_id.is_not(None))
    )).scalar_one_or_none()
    if latest is not None and datetime.now(UTC) - latest < MIN_SYNC_INTERVAL:
        return {"skipped": True, "reason": "Read from Stripe moments ago"}
    result = await sync_company(ctx.company.id)  # in its own sessions; this request's holds no locks
    if result.get("error"):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, result["error"])
    return result


@router.post("/offers", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def propose_offer(body: OfferCreate, ctx: CompanyContext = Depends(company_context)):
    """Ask the Finance Director to propose something to sell on a live landing page (the owner approves it)."""
    launch = await ctx.session.get(Launch, body.launch_id)
    if launch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Launch not found")
    company = await ctx.session.get(Company, ctx.company.id, with_for_update=True)
    task = await revenue_ops.start_offer_proposal(ctx.session, company, ctx.user_id, launch, body.instructions)
    await ctx.session.commit()
    return task


@router.post("/offers/{offer_id}/stop", response_model=OfferOut)
async def stop_selling(offer_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    offer = await ctx.session.get(Offer, offer_id, with_for_update=True)
    if offer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Offer not found")
    company = await ctx.session.get(Company, ctx.company.id, with_for_update=True)
    await revenue_ops.stop_offer(ctx.session, company, ctx.user_id, offer)
    await ctx.session.commit()
    await ctx.session.refresh(offer)
    return (await _offers_out(ctx.session, [offer]))[0]
