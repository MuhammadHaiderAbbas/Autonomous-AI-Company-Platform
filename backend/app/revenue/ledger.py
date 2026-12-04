"""Money in minor units, and the revenue figures ACOS reports: only payments read from Stripe, minus their refunds
and disputes, with test-mode payments kept apart."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Payment, PaymentAdjustment

# Currencies Stripe charges in whole units (no pence or cents).
ZERO_DECIMAL = {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf",
                "xof", "xpf"}
SYMBOLS = {"gbp": "£", "usd": "$", "eur": "€"}

# A refund counts from the moment it is issued (pending included), and not when it failed or was cancelled.
REFUND_COUNTS = {"pending", "requires_action", "succeeded"}
# During a chargeback the funds are held or withdrawn; they return only if the dispute is won. Inquiries
# (warning_*) and prevented disputes do not withdraw funds (a prevented one is settled by a refund, counted above).
DISPUTE_COUNTS = {"needs_response", "under_review", "appeal_needs_response", "appeal_under_review", "lost"}


def _exponent(currency: str) -> int:
    return 0 if currency.lower() in ZERO_DECIMAL else 2


def to_minor(amount: Decimal, currency: str) -> int:
    return int((Decimal(amount) * (10 ** _exponent(currency))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_major(minor: int, currency: str) -> Decimal:
    exponent = _exponent(currency)
    return (Decimal(minor) / (10 ** exponent)).quantize(Decimal(1).scaleb(-exponent))


def format_money(minor: int, currency: str) -> str:
    amount = to_major(minor, currency)
    symbol = SYMBOLS.get(currency.lower())
    return f"{symbol}{amount:,}" if symbol else f"{amount:,} {currency.upper()}"


def counts(adjustment: PaymentAdjustment) -> bool:
    statuses = REFUND_COUNTS if adjustment.kind == "refund" else DISPUTE_COUNTS
    return adjustment.status in statuses


@dataclass
class Totals:
    currency: str
    livemode: bool
    payments: int = 0
    gross: int = 0
    refunded: int = 0
    disputed: int = 0

    @property
    def net(self) -> int:
        return max(0, self.gross - self.refunded - self.disputed)

    def as_dict(self) -> dict[str, Any]:
        major = {k: str(to_major(getattr(self, k), self.currency)) for k in ("gross", "refunded", "disputed", "net")}
        return {"currency": self.currency.upper(), "livemode": self.livemode, "payments": self.payments, **major}


@dataclass
class Ledger:
    totals: list[Totals] = field(default_factory=list)
    payments: list[dict[str, Any]] = field(default_factory=list)

    def net(self, currency: str, livemode: bool = True) -> int:
        return sum(t.net for t in self.totals if t.currency == currency.lower() and t.livemode == livemode)


async def ledger(session: AsyncSession, company_ids: list[uuid.UUID] | None = None, recent: int = 50) -> Ledger:
    """Revenue for the companies in scope (row-level security limits what this sees), per currency and mode."""
    query = select(Payment).order_by(Payment.paid_at.desc())
    adjustments_query = select(PaymentAdjustment)
    if company_ids is not None:
        query = query.where(Payment.company_id.in_(company_ids))
        adjustments_query = adjustments_query.where(PaymentAdjustment.company_id.in_(company_ids))
    payments = (await session.execute(query)).scalars().all()
    by_payment: dict[uuid.UUID, list[PaymentAdjustment]] = {}
    for adjustment in (await session.execute(adjustments_query)).scalars().all():
        by_payment.setdefault(adjustment.payment_id, []).append(adjustment)
    totals: dict[tuple[str, bool], Totals] = {}
    result = Ledger()
    for payment in payments:
        currency = payment.currency.lower()
        total = totals.setdefault((currency, payment.livemode), Totals(currency, payment.livemode))
        refunded = sum(a.amount for a in by_payment.get(payment.id, []) if a.kind == "refund" and counts(a))
        disputed = sum(a.amount for a in by_payment.get(payment.id, []) if a.kind == "dispute" and counts(a))
        # Never take more off a payment than it brought in (a refund and a dispute of the same charge).
        refunded = min(refunded, payment.amount)
        disputed = min(disputed, payment.amount - refunded)
        total.payments += 1
        total.gross += payment.amount
        total.refunded += refunded
        total.disputed += disputed
        if len(result.payments) < recent:
            state = "paid"
            if refunded >= payment.amount and payment.amount:
                state = "refunded"
            elif refunded:
                state = "partly refunded"
            if disputed:
                state = "disputed"
            result.payments.append({
                "id": str(payment.id), "offer_id": str(payment.offer_id), "paid_at": payment.paid_at.isoformat(),
                "amount": str(to_major(payment.amount, currency)), "currency": currency.upper(),
                "refunded": str(to_major(refunded, currency)), "disputed": str(to_major(disputed, currency)),
                "livemode": payment.livemode, "status": state,
            })
    result.totals = sorted(totals.values(), key=lambda t: (not t.livemode, t.currency))
    return result
