"""Public endpoints that published landing pages and apps call: waitlist signups, and anonymous visit and app-open
counts.

No authentication: a request names a landing page by its unguessable site key and can only read that one launch
(row-level security, see migration 0003) before writing in its company's scope. Every request is rate limited and
size limited; a hidden honeypot field drops form-filling bots; responses never reveal whether an email address is
already on the list. Nothing identifying is stored for visits, and signups keep only what the visitor typed.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db import Scope, new_session, set_scope
from app.launch import guard
from app.launch.site import consent_text
from app.models import AppOpen, Company, Launch, PageView, Product, WaitlistSignup
from app.schemas import PublicSignup, PublicVisit

router = APIRouter(prefix="/public", tags=["public"])

MAX_BODY_BYTES = 8 * 1024
MAX_SOURCES_PER_DAY = 40
SITE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


async def _body(request: Request) -> dict[str, Any]:
    """The JSON body, sent as text/plain by the landing page so that browsers make a simple CORS request."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(413, "Request too large")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise HTTPException(413, "Request too large")
        chunks.append(chunk)
    try:
        data = json.loads(b"".join(chunks) or b"{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON") from exc
    if not isinstance(data, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON")
    return data


def _limit(request: Request, site_key: str, per_client: guard.Rule, per_site: guard.Rule, kind: str) -> None:
    host = request.client.host if request.client else None
    wait = guard.limiter.allow(f"{kind}:c:{guard.client_key(site_key, host)}", per_client) or \
        guard.limiter.allow(f"{kind}:s:{site_key}", per_site)
    if wait:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests",
                            headers={"Retry-After": str(int(wait) + 1)})


def _check_key(site_key: str) -> None:
    if not SITE_KEY_RE.match(site_key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown site")


async def _open_launch(session, site_key: str, *, app: bool = False) -> Launch:
    """Find the launch for this key (the session sees no other) and switch to its company's scope. A published app
    keeps counting opens after its waitlist is closed."""
    launch = (await session.execute(select(Launch).where(Launch.site_key == site_key))).scalar_one_or_none()
    if launch is None or launch.published_at is None or (app and launch.app_published_at is None):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown site")
    if launch.status == "cancelled" and not app:
        raise HTTPException(status.HTTP_410_GONE, "This waitlist is closed")
    await set_scope(session, Scope(company_id=launch.company_id))
    return launch


@router.post("/sites/{site_key}/signup")
async def signup(site_key: str, request: Request) -> dict[str, bool]:
    _check_key(site_key)
    _limit(request, site_key, guard.SIGNUP_PER_CLIENT, guard.SIGNUP_PER_SITE, "signup")
    try:
        body = PublicSignup.model_validate(await _body(request))
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
        raise HTTPException(422, f"Invalid {', '.join(fields) or 'request'}") \
            from exc
    if body.website.strip():
        return {"ok": True}  # a bot filled the hidden field: pretend success, store nothing
    if not body.consent:
        raise HTTPException(422, "Consent is required to join the waitlist")
    async with new_session(Scope(site_key=site_key)) as session:
        launch = await _open_launch(session, site_key)
        company = await session.get(Company, launch.company_id)
        product = await session.get(Product, launch.product_id)
        await session.execute(
            insert(WaitlistSignup).values(
                company_id=launch.company_id, launch_id=launch.id, email=str(body.email).strip().lower(),
                message=body.message.strip(), source=guard.normalize_source(body.source),
                consent_text=consent_text(company.name, product.name),
            ).on_conflict_do_nothing(index_elements=["launch_id", "email"])
        )
        await session.commit()
    return {"ok": True}  # the same answer whether or not the address was already on the list


async def _count(request: Request, site_key: str, model: type[PageView] | type[AppOpen], *, app: bool) -> Response:
    """Add one to today's anonymous counter for this page (or app) and traffic source."""
    _check_key(site_key)
    _limit(request, site_key, guard.VISIT_PER_CLIENT, guard.VISIT_PER_SITE, "app" if app else "visit")
    try:
        body = PublicVisit.model_validate(await _body(request))
    except ValidationError as exc:
        raise HTTPException(422, "Invalid request") from exc
    source = guard.normalize_source(body.source)
    today = datetime.now(UTC).date()
    counter = model.opens if model is AppOpen else model.views
    async with new_session(Scope(site_key=site_key)) as session:
        launch = await _open_launch(session, site_key, app=app)
        known = (await session.execute(
            select(func.count()).where(model.launch_id == launch.id, model.day == today)
        )).scalar_one()
        if known >= MAX_SOURCES_PER_DAY:
            exists = (await session.execute(select(counter).where(
                model.launch_id == launch.id, model.day == today, model.source == source))).first()
            source = source if exists else "other"
        stmt = insert(model).values(company_id=launch.company_id, launch_id=launch.id, day=today, source=source,
                                    **{counter.key: 1})
        await session.execute(stmt.on_conflict_do_update(
            index_elements=["launch_id", "day", "source"], set_={counter.key: counter + 1}))
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sites/{site_key}/visit", status_code=status.HTTP_204_NO_CONTENT)
async def visit(site_key: str, request: Request) -> Response:
    return await _count(request, site_key, PageView, app=False)


@router.post("/sites/{site_key}/app-open", status_code=status.HTTP_204_NO_CONTENT)
async def app_open(site_key: str, request: Request) -> Response:
    return await _count(request, site_key, AppOpen, app=True)
