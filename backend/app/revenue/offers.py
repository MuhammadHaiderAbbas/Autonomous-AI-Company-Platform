"""Shared helpers for offers: the owner's Stripe connection, checks on what Stripe returns, and what the landing page
shows for an offer on sale."""

from __future__ import annotations

import re
import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Integration, Offer
from app.revenue.ledger import format_money

STRIPE_ID = re.compile(r"^[a-z]+_[A-Za-z0-9_]{1,250}$")


async def stripe_integration(session: AsyncSession, owner_id: uuid.UUID) -> Integration | None:
    return (await session.execute(
        select(Integration).where(Integration.owner_id == owner_id, Integration.provider == "stripe")
    )).scalar_one_or_none()


def stripe_mode(integration: Integration | None) -> str | None:
    """'test' or 'live' for a connected key (recorded when it was connected), None when Stripe is not connected."""
    if integration is None:
        return None
    return "live" if (integration.details or {}).get("mode") == "live" else "test"


def checked_id(value: Any, prefix: str) -> str:
    """A Stripe object ID, checked before it is stored or used in a request path."""
    text = str(value or "")
    if not STRIPE_ID.match(text) or not text.startswith(prefix + "_"):
        raise ValueError(f"Stripe returned an unexpected {prefix} ID")
    return text


def checked_url(value: Any) -> str:
    """The Payment Link's address: https only (plain http is accepted only from a local fake Stripe)."""
    text = str(value or "")
    parts = urlsplit(text)
    allowed = ("https", "http") if get_settings().stripe_api_url.startswith("http://") else ("https",)
    if parts.scheme not in allowed or not parts.netloc or any(c in text for c in "\"'<> \n\r\t\\"):
        raise ValueError("Stripe returned an unexpected Payment Link address")
    return text


def thanks_url(site_url: str | None) -> str | None:
    if not site_url or urlsplit(site_url).scheme not in ("https", "http"):
        return None
    return site_url.split("#")[0].split("?")[0].rstrip("/") + "/thanks.html"


def site_offer(offer: Offer | None) -> dict[str, Any] | None:
    """What the landing page shows for an offer on sale."""
    if offer is None or offer.status != "live" or not offer.payment_link_url:
        return None
    return {"name": offer.name, "description": offer.description, "button_label": offer.button_label or "Buy now",
            "price": format_money(offer.unit_amount, offer.currency), "url": offer.payment_link_url,
            "livemode": bool(offer.livemode)}


async def live_site_offer(session: AsyncSession, launch_id: uuid.UUID) -> dict[str, Any] | None:
    offer = (await session.execute(
        select(Offer).where(Offer.launch_id == launch_id, Offer.status == "live")
    )).scalar_one_or_none()
    return site_offer(offer)
