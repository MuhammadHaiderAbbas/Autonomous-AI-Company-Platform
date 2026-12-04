"""Revenue phase: a company sells something on its live landing page through a Stripe Payment Link on the owner's
Stripe account.

    (owner asks) pricing.propose ─→ (owner approves, may change the price) ─→ offer.create ─→ site.deploy ─→ …
                       ↑                       │ rejected with a note
                       └───────────────────────┘
    (owner stops selling) the link is deactivated at once ─→ site.deploy

* The Finance Director proposes one offer: what the buyer gets and a one-time price, capped at the owner's maximum.
* Nothing is sold until the owner approves it. Approving creates a Stripe Product, Price and Payment Link with the
  owner's key; the landing page is then republished with a Buy button that links to Stripe's hosted checkout.
* Revenue is recorded only from what ACOS reads back from Stripe (``app/revenue/sync.py``). Agents never see the key
  and cannot record a payment.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.crypto import SecretError, decrypt
from app.launch import metrics as launch_metrics
from app.models import Approval, Company, Decision, Launch, Offer, Product, Task
from app.orchestration import outputs as o
from app.orchestration.engine import (
    Finalizer,
    LimitExceeded,
    TaskCancelled,
    TaskContext,
    TaskFailure,
    company_settings,
    create_approval,
    enqueue,
    now,
)
from app.orchestration.launch import ACTIVE_TASK_STATUSES, _guard_idle, _launch, _next, _run
from app.revenue.ledger import format_money, to_minor
from app.revenue.offers import checked_id, checked_url, stripe_integration, stripe_mode, thanks_url
from app.revenue.stripe import Stripe, StripeError, key_mode

FINANCE = "finance_director"
MIN_PRICE = Decimal("1")
MAX_PRICE = Decimal("10000")


async def stripe_key(session: AsyncSession, company: Company) -> tuple[str, str]:
    """The owner's Stripe key and its mode ('test' or 'live'). Only platform code calls this, never an agent."""
    integration = await stripe_integration(session, company.owner_id)
    if integration is None:
        raise TaskFailure("Stripe is not connected. Connect it under Integrations, then approve the retry.")
    try:
        key = decrypt(integration.token_ciphertext, bound_to=str(integration.owner_id))
    except SecretError as exc:
        raise TaskFailure(str(exc)) from exc
    return key, key_mode(key) or "test"


async def _offer(session: AsyncSession, ctx: TaskContext, lock: bool = False) -> Offer:
    offer = await session.get(Offer, uuid.UUID(ctx.task.input["offer_id"]), with_for_update=lock)
    if offer is None or offer.status != "creating":
        raise TaskCancelled("The offer is no longer waiting to be created.")
    return offer


def _brief(product: Product, launch: Launch, visits: int, signups: int, opens: int) -> str:
    spec = product.spec or {}
    pricing = spec.get("pricing_hypothesis") or {}
    prices = ", ".join(f"{p.get('tier')}: £{p.get('price_gbp_per_month')}/month"
                       for p in pricing.get("price_points", []))
    scope = "\n".join(f"- {s}" for s in spec.get("mvp_scope", []))
    users = "; ".join(str(u.get("segment")) for u in spec.get("target_users", []))
    app = (f"The app is live for customers at {launch.app_url} and was opened {opens} times (recorded)."
           if launch.app_published_at else
           "The app itself is NOT available to customers yet: only the landing page and its waitlist are live.")
    since = launch.published_at.date().isoformat() if launch.published_at else "?"
    return (f"Product: {product.name} — {product.tagline}\nProblem: {spec.get('problem_statement', '')}\n"
            f"Target users: {users}\nValue proposition: {spec.get('value_proposition', '')}\n"
            f"MVP scope:\n{scope}\nPricing hypothesis from the product spec (never tested): {prices or 'not set'}\n"
            f"{app}\nRECORDED since the page went live on {since}: {visits} visits, {signups} waitlist signups.")


# -------------------------------------------------------------------------------------------- pricing.propose


async def pricing_propose(ctx: TaskContext) -> Finalizer:
    feedback = str(ctx.task.input.get("feedback") or "")
    async with ctx.session() as session:
        launch = await _launch(session, ctx)
        if launch.published_at is None:
            raise TaskCancelled("The landing page is not live, so there is nothing to sell on.")
        product = await session.get(Product, launch.product_id)
        company = await session.get(Company, ctx.company.id)
        visits, signups, opens = (await launch_metrics.totals(session, [launch.id]))[launch.id]
        current = (await session.execute(
            select(Offer).where(Offer.launch_id == launch.id, Offer.status == "live")
        )).scalar_one_or_none()
        previous = None
        if ctx.task.input.get("previous_offer_id"):
            previous = await session.get(Offer, uuid.UUID(ctx.task.input["previous_offer_id"]))
        mode = stripe_mode(await stripe_integration(session, company.owner_id))
    maximum = Decimal(str(company_settings(company)["max_offer_price"]))
    extra = ""
    if current is not None:
        extra += (f"\nOn sale now (this offer will replace it): {current.name} at "
                  f"{format_money(current.unit_amount, current.currency)}.\n")
    if previous is not None:
        extra += (f"\nThe owner rejected this proposal: {previous.name} at "
                  f"{format_money(previous.unit_amount, previous.currency)} — {previous.description}\n")
    if feedback:
        extra += f"\nThe owner's instructions:\n{feedback}\n"
    proposal = await ctx.ask(
        "pricing.propose",
        f"{_brief(product, launch, visits, signups, opens)}\n{extra}\n"
        f"Task: propose ONE offer to sell on the landing page now, as a one-time payment through Stripe's hosted "
        f"checkout (no subscriptions). Price it in {company.currency}, between 1 and {maximum} (the owner's "
        "maximum). Describe exactly what the buyer gets and when, using only what exists today or what the "
        "owner has asked for: if the app is not available yet, say so plainly (e.g. early-access or founding-"
        "supporter terms). No invented guarantees, deadlines, discounts or scarcity. Cite the recorded numbers "
        "above as evidence; a waitlist is interest, not proof of willingness to pay.",
        o.PricingProposal, effort="medium", max_tokens=3000,
        hints={"product_name": product.name, "signups": signups},
    )
    simulated = "simulated" in ctx.notes

    async def finalize(session: AsyncSession) -> dict:
        company = await session.get(Company, ctx.company.id, with_for_update=True)
        record = await _launch(session, ctx, lock=True)
        maximum_now = Decimal(str(company_settings(company)["max_offer_price"]))
        asked = Decimal(str(proposal.price)).quantize(Decimal("0.01"))
        price = min(max(asked, MIN_PRICE), maximum_now, MAX_PRICE)
        currency = company.currency.lower()
        offer = Offer(
            company_id=company.id, launch_id=record.id, product_id=record.product_id, status="awaiting_approval",
            name=(proposal.offer_name.strip() or product.name)[:120], description=proposal.description.strip(),
            button_label=(proposal.button_label.strip() or "Buy now")[:40], unit_amount=to_minor(price, currency),
            currency=currency, simulated=simulated,
            proposal={**proposal.model_dump(mode="json"), "proposed_price": str(asked),
                      "capped": price != asked, "maximum": str(maximum_now), "feedback": feedback,
                      "proposed_by": ctx.agent.name},
        )
        session.add(offer)
        await session.flush()
        money = format_money(offer.unit_amount, currency)
        capped = (f" (the Finance Director proposed {format_money(to_minor(asked, currency), currency)}; capped "
                  f"at your maximum)" if price != asked else "")
        if mode == "live":
            where = "LIVE mode: buyers will be charged real money."
        else:
            where = "TEST mode: no real money moves (Stripe test cards only)."
        warning = ("\n\nThis proposal was written in simulation mode (no AI model is configured). It can only be "
                   "sold with a Stripe test key.") if simulated else ""
        company.status, company.pause_reason = "paused", "awaiting_owner"
        await create_approval(
            session, company=company, action_type="start_selling",
            title=f"Sell “{offer.name}” for {money}"[:255],
            description=(f"{offer.description}\n\nPrice: {money}, one-time{capped}. Stripe: {where}\n\n"
                         f"Why: {proposal.rationale}\n\nApproving creates a Product, a Price and a Payment Link on "
                         "your Stripe account and republishes the landing page with a Buy button. Set a different "
                         "amount to change the price. Reject with a note to have it rethought, or without one to "
                         f"drop it.{warning}"),
            payload={"offer_id": str(offer.id), "launch_id": str(record.id), "amount": str(price),
                     "currency": currency.upper()},
            requested_by=ctx.agent, task_id=ctx.task.id,
        )
        session.add(Decision(
            company_id=company.id, agent_id=ctx.agent.id, task_id=ctx.task.id, decision_type="offer_proposed",
            title=f"Proposed: {offer.name} at {money}"[:255], rationale=proposal.rationale,
            decision={"offer_id": str(offer.id), "price": str(price), "currency": currency.upper()},
            evidence=proposal.evidence, risk_level="medium",
        ))
        return {"summary": f"Proposed {offer.name} at {money}", "offer_id": str(offer.id), "price": str(price)}

    return finalize


# ----------------------------------------------------------------------------------------------- offer.create


async def _save(ctx: TaskContext, offer_id: uuid.UUID, **values: Any) -> None:
    """Record each Stripe object as soon as it exists, so a retry continues instead of starting again."""
    async with ctx.session() as session:
        offer = await session.get(Offer, offer_id, with_for_update=True)
        for name, value in values.items():
            setattr(offer, name, value)
        await session.commit()


async def offer_create(ctx: TaskContext) -> Finalizer:
    async with ctx.session() as session:
        offer = await _offer(session, ctx)
        launch = await _launch(session, ctx)
        key, mode = await stripe_key(session, ctx.company)
        replacing = (await session.execute(
            select(Offer).where(Offer.launch_id == launch.id, Offer.status == "live")
        )).scalars().all()
    if offer.simulated and mode == "live":
        raise TaskFailure("This offer was written in simulation mode and cannot be sold with a live Stripe key.")
    metadata = {"acos_offer": str(offer.id), "acos_company": str(offer.company_id)}
    product_id, price_id = offer.stripe_product_id, offer.stripe_price_id
    link_id, link_url, livemode = offer.stripe_payment_link_id, offer.payment_link_url, offer.livemode
    try:
        async with Stripe(key) as stripe:
            if not product_id:
                created = await stripe.create_product(
                    name=offer.name, description=offer.description, metadata=metadata,
                    idempotency_key=f"acos-offer-{offer.id}-product")
                product_id = checked_id(created.get("id"), "prod")
                await _save(ctx, offer.id, stripe_product_id=product_id)
            if not price_id:
                created = await stripe.create_price(product=product_id, unit_amount=offer.unit_amount,
                                                    currency=offer.currency, metadata=metadata,
                                                    idempotency_key=f"acos-offer-{offer.id}-price")
                price_id = checked_id(created.get("id"), "price")
                await _save(ctx, offer.id, stripe_price_id=price_id)
            if not link_id:
                created = await stripe.create_payment_link(price=price_id, redirect_url=thanks_url(launch.site_url),
                                                           metadata=metadata,
                                                           idempotency_key=f"acos-offer-{offer.id}-link")
                link_id, link_url = checked_id(created.get("id"), "plink"), checked_url(created.get("url"))
                livemode = bool(created.get("livemode"))
                await _save(ctx, offer.id, stripe_payment_link_id=link_id, payment_link_url=link_url,
                            livemode=livemode)
            for old in replacing:  # one offer on sale per page: the new one replaces it
                if old.stripe_payment_link_id:
                    await _deactivate(stripe, old.stripe_payment_link_id)
    except ValueError as exc:
        raise TaskFailure(str(exc)) from exc

    async def finalize(session: AsyncSession) -> dict:
        company = await session.get(Company, ctx.company.id, with_for_update=True)
        record = await _offer(session, ctx, lock=True)
        page = await _launch(session, ctx, lock=True)
        replaced = (await session.execute(
            select(Offer).where(Offer.launch_id == page.id, Offer.status == "live").with_for_update()
        )).scalars().all()
        for old in replaced:
            old.status, old.stopped_at = "replaced", now()
        await session.flush()  # the page's previous offer stops being live before this one starts
        record.status, record.live_at = "live", now()
        money = format_money(record.unit_amount, record.currency)
        mode_note = "" if livemode else " (Stripe test mode)"
        audit(session, action="offer.live", company_id=company.id, actor_type="agent", actor_id=ctx.agent.id,
              actor_name=ctx.agent.name, resource_type="offer", resource_id=record.id,
              summary=f"Created the Stripe Payment Link for {record.name} at {money}{mode_note}",
              metadata={"payment_link": link_id, "livemode": livemode, "replaced": [str(o.id) for o in replaced]})
        page.status = "publishing"
        await _next(session, ctx, company, page, "site.deploy", "Republish the landing page with the Buy button")
        return {"summary": f"{record.name} is on sale at {money}{mode_note}", "payment_link_url": link_url}

    return finalize


async def _deactivate(stripe: Stripe, link_id: str) -> None:
    try:
        await stripe.set_payment_link_active(checked_id(link_id, "plink"), False)
    except StripeError as exc:
        if exc.status != 404:  # already gone from Stripe: nothing left to switch off
            raise


def revenue_kinds(task_kind: type) -> list[Any]:
    return [
        task_kind("pricing.propose", FINANCE, "Propose one offer and price to sell on the landing page.",
                  pricing_propose, ["One-time price within the owner's maximum", "Only true, deliverable terms",
                                    "Evidence quoted from recorded numbers"]),
        task_kind("offer.create", FINANCE, "Create the approved offer's Stripe Payment Link.", offer_create,
                  ["Product, Price and Payment Link created once", "Landing page republished"]),
    ]


# ---------------------------------------------------------------------------------------------- owner actions


async def _pending_offer(session: AsyncSession, launch: Launch) -> Offer | None:
    return (await session.execute(
        select(Offer).where(Offer.launch_id == launch.id, Offer.status.in_(("awaiting_approval", "creating")))
    )).scalar_one_or_none()


async def start_offer_proposal(session: AsyncSession, company: Company, user_id: uuid.UUID, launch: Launch,
                               feedback: str = "") -> Task:
    if launch.published_at is None or launch.status == "cancelled":
        raise HTTPException(status.HTTP_409_CONFLICT, "The landing page must be live before it can sell anything")
    if await stripe_integration(session, company.owner_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect Stripe under Integrations first")
    if await _pending_offer(session, launch) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An offer for this page is already waiting or being created")
    await _guard_idle(session, company)
    product = await session.get(Product, launch.product_id)
    audit(session, action="offer.requested", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="launch", resource_id=launch.id,
          summary=f"Asked the Finance Director to propose an offer for {product.name}")
    return await _run(session, company, user_id, launch, "pricing.propose", f"Propose an offer for {product.name}",
                      feedback=feedback[:2000])


async def _republish(session: AsyncSession, company: Company, user_id: uuid.UUID, launch: Launch) -> Task | None:
    """Republish the page without the offer. A paused company publishes it when it is resumed."""
    if launch.status == "cancelled" or not launch.repo_full_name:
        return None
    if company.status == "idle" or company.current_cycle_id is None:
        if company.status == "idle":
            company.status, company.pause_reason = "running", None
        company.current_cycle_id = uuid.uuid4()
    try:
        return await enqueue(session, company=company, kind="site.deploy",
                             title="Republish the landing page without the Buy button", created_by_user_id=user_id,
                             cycle_id=company.current_cycle_id, priority=70, input={"launch_id": str(launch.id)})
    except (LimitExceeded, TaskFailure):
        return None  # the link is already off; the owner can republish the page later


async def stop_offer(session: AsyncSession, company: Company, user_id: uuid.UUID, offer: Offer) -> Offer:
    """Stop selling now: the Payment Link is switched off in Stripe before anything else, then the page is
    republished without its Buy button. Payments already made stay recorded and are still kept up to date."""
    if offer.status != "live":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an offer on sale can be stopped")
    if offer.stripe_payment_link_id:
        try:
            key, _ = await stripe_key(session, company)
            async with Stripe(key) as stripe:
                await _deactivate(stripe, offer.stripe_payment_link_id)
        except (TaskFailure, StripeError, ValueError) as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                f"{exc} The offer is still on sale; you can also deactivate the Payment Link in "
                                "your Stripe dashboard.") from exc
    offer.status, offer.stopped_at = "stopped", now()
    launch = await session.get(Launch, offer.launch_id, with_for_update=True)
    task = await _republish(session, company, user_id, launch)
    audit(session, action="offer.stopped", company_id=company.id, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="offer", resource_id=offer.id,
          summary=f"Stopped selling {offer.name}: the Stripe Payment Link is deactivated"
                  + ("; the page is being republished without it" if task else ""))
    return offer


async def resolve_offer(session: AsyncSession, approval: Approval, company: Company, user_id: uuid.UUID,
                        approve: bool, note: str | None, amount: Decimal | None) -> bool:
    """The owner's answer to a proposed offer. Returns whether work was queued (so the company should resume)."""
    payload = approval.action_payload or {}
    offer = await session.get(Offer, uuid.UUID(payload["offer_id"]), with_for_update=True)
    if offer is None or offer.status != "awaiting_approval":
        raise HTTPException(status.HTTP_409_CONFLICT, "This offer is no longer waiting for approval")
    launch = await session.get(Launch, offer.launch_id, with_for_update=True)
    if launch is None or launch.status == "cancelled" or launch.published_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The landing page for this offer is closed")
    cycle = company.current_cycle_id or launch.cycle_id or uuid.uuid4()
    company.current_cycle_id = cycle
    try:
        if approve:
            mode = stripe_mode(await stripe_integration(session, company.owner_id))
            if mode is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Connect Stripe under Integrations, then approve")
            if offer.simulated and mode == "live":
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    "This offer was written in simulation mode, so it can only be sold with a Stripe "
                                    "test key. Connect a test key, or reject it and ask again once an AI model is "
                                    "configured.")
            if amount is not None:
                if not MIN_PRICE <= amount <= MAX_PRICE:
                    raise HTTPException(422, f"The price must be between {MIN_PRICE} and {MAX_PRICE}")
                offer.unit_amount = to_minor(amount, offer.currency)
                approval.action_payload = {**payload, "approved_amount": str(amount)}
            offer.status = "creating"
            await enqueue(session, company=company, kind="offer.create",
                          title=f"Create the Stripe Payment Link for {offer.name}"[:255], created_by_user_id=user_id,
                          cycle_id=cycle, input={"launch_id": str(launch.id), "offer_id": str(offer.id)})
            return True
        offer.status = "rejected"
        if note:
            await enqueue(session, company=company, kind="pricing.propose", title="Rethink the offer",
                          created_by_user_id=user_id, cycle_id=cycle,
                          input={"launch_id": str(launch.id), "feedback": note[:2000],
                                 "previous_offer_id": str(offer.id)})
            return True
    except LimitExceeded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{exc}. Raise 'Tasks per cycle' in the company settings, then try again.") from exc
    active = (await session.execute(
        select(func.count()).where(Task.company_id == company.id, Task.status.in_(ACTIVE_TASK_STATUSES))
    )).scalar_one()
    if not active and company.status == "paused" and company.pause_reason == "awaiting_owner":
        company.status, company.pause_reason, company.current_cycle_id = "idle", None, None
    return False


async def has_open_offer(session: AsyncSession, launch: Launch) -> bool:
    """Whether the page sells something, or is about to (closing the waitlist must wait for that to stop)."""
    return (await session.execute(
        select(Offer.id).where(Offer.launch_id == launch.id, Offer.status.in_(("creating", "live")))
    )).first() is not None

