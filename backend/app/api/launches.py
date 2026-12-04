"""Launch phase endpoints for the owner: start a launch, watch it, preview the landing page, read the results,
manage the waitlist and the drafts agents wrote, and ask agents for revisions, replies and reviews."""

from __future__ import annotations

import csv
import io
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.builds import _github
from app.audit import audit
from app.config import get_settings
from app.deps import CompanyContext, company_context
from app.launch import metrics
from app.launch.site import ACCENTS, STYLE_CSS, render_index
from app.models import Company, ContentDraft, Launch, Product, WaitlistSignup
from app.orchestration import launch as launch_ops
from app.orchestration import ship as ship_ops
from app.orchestration.engine import now
from app.revenue.offers import live_site_offer
from app.schemas import (
    AppBuildRequest,
    BuildOut,
    DraftOut,
    DraftUpdate,
    LaunchCreate,
    LaunchOut,
    LaunchUpdate,
    RevisionRequest,
    SignupOut,
    TaskOut,
)

router = APIRouter(prefix="/companies/{company_id}/launches", tags=["launches"])

LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1")


def _warnings(launch: Launch) -> list[str]:
    host = urlsplit(launch.api_base).hostname or ""
    if host in LOCAL_HOSTS or host.endswith(".local") or urlsplit(launch.api_base).scheme != "https":
        setting = ("SUPABASE_URL to your Supabase project's HTTPS address" if launch.api_key
                   else "PUBLIC_URL to this instance's public HTTPS address")
        return [f"The landing page sends signups to {launch.api_base}, which people on the internet cannot reach "
                f"(or is not HTTPS). Set {setting} before launching for real; the waitlist form will not work "
                "otherwise."]
    return []


def _api_base(request: Request) -> str:
    """Where published pages send signups and counts: Supabase in serverless mode, else this server."""
    settings = get_settings()
    return (settings.supabase_url or settings.public_url or str(request.base_url)).rstrip("/")


def _api_key() -> str:
    """The public key pages send to Supabase in serverless mode (empty when they call this server)."""
    settings = get_settings()
    return settings.supabase_publishable_key if settings.supabase_url else ""


async def _out(session: AsyncSession, rows: list[Launch]) -> list[LaunchOut]:
    counts = await metrics.totals(session, [r.id for r in rows])
    return [LaunchOut.model_validate(r).model_copy(update={
        "visits": counts.get(r.id, (0, 0, 0))[0], "signups": counts.get(r.id, (0, 0, 0))[1],
        "app_opens": counts.get(r.id, (0, 0, 0))[2], "warnings": _warnings(r)})
        for r in rows]


async def _get(ctx: CompanyContext, launch_id: uuid.UUID, lock: bool = False) -> Launch:
    launch = await ctx.session.get(Launch, launch_id, with_for_update=lock)
    if launch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Launch not found")
    return launch


async def _company(ctx: CompanyContext) -> Company:
    return await ctx.session.get(Company, ctx.company.id, with_for_update=True)


@router.get("", response_model=list[LaunchOut])
async def list_launches(ctx: CompanyContext = Depends(company_context)):
    rows = (await ctx.session.execute(select(Launch).order_by(Launch.created_at.desc()))).scalars().all()
    return await _out(ctx.session, list(rows))


@router.post("", response_model=LaunchOut, status_code=status.HTTP_201_CREATED)
async def start_launch(body: LaunchCreate, request: Request, ctx: CompanyContext = Depends(company_context)):
    s = ctx.session
    if await _github(s, ctx.company.owner_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect GitHub under Integrations before starting a launch")
    product = await s.get(Product, body.product_id, with_for_update=True)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    api_base = _api_base(request)
    launch = await launch_ops.start_launch(
        s, await _company(ctx), ctx.user_id, product=product, contact_email=str(body.contact_email),
        api_base=api_base, repo_name_=body.repo_name, repo_owner=body.repo_owner, signup_goal=body.signup_goal,
        api_key=_api_key())
    await s.commit()
    await s.refresh(launch)
    return (await _out(s, [launch]))[0]


@router.get("/{launch_id}", response_model=LaunchOut)
async def get_launch(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    return (await _out(ctx.session, [await _get(ctx, launch_id)]))[0]


@router.patch("/{launch_id}", response_model=LaunchOut)
async def update_launch(launch_id: uuid.UUID, body: LaunchUpdate, ctx: CompanyContext = Depends(company_context)):
    launch = await _get(ctx, launch_id, lock=True)
    launch.signup_goal = body.signup_goal
    audit(ctx.session, action="launch.updated", company_id=ctx.company.id, actor_type="user", actor_id=ctx.user_id,
          actor_name="Owner", resource_type="launch", resource_id=launch.id,
          summary=f"Set the signup goal to {body.signup_goal}")
    await ctx.session.commit()
    await ctx.session.refresh(launch)
    return (await _out(ctx.session, [launch]))[0]


@router.post("/{launch_id}/cancel", response_model=LaunchOut)
async def cancel_launch(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    launch = await _get(ctx, launch_id, lock=True)
    await launch_ops.cancel_launch(ctx.session, await _company(ctx), ctx.user_id, launch)
    await ctx.session.commit()
    await ctx.session.refresh(launch)
    return (await _out(ctx.session, [launch]))[0]


@router.post("/{launch_id}/revise", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def revise(launch_id: uuid.UUID, body: RevisionRequest, request: Request,
                 ctx: CompanyContext = Depends(company_context)):
    launch = await _get(ctx, launch_id, lock=True)
    if launch.status == "live":
        # Republishing picks up a changed PUBLIC_URL, so a page published with an unreachable address can be fixed.
        launch.api_base, launch.api_key = _api_base(request), _api_key()
    task = await launch_ops.request_revision(ctx.session, await _company(ctx), ctx.user_id, launch, body.note)
    await ctx.session.commit()
    return task


@router.post("/{launch_id}/app", response_model=BuildOut, status_code=status.HTTP_201_CREATED)
async def build_app(launch_id: uuid.UUID, body: AppBuildRequest, request: Request,
                    ctx: CompanyContext = Depends(company_context)):
    """Ask the engineers to build the product's browser app (or to change the live one)."""
    if await _github(ctx.session, ctx.company.owner_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect GitHub under Integrations before building the app")
    launch = await _get(ctx, launch_id, lock=True)
    if launch.status == "live":
        # the app and the republished page count opens at the current address
        launch.api_base, launch.api_key = _api_base(request), _api_key()
    build = await ship_ops.start_app_build(ctx.session, await _company(ctx), ctx.user_id, launch,
                                           override=body.override, brief=body.brief)
    await ctx.session.commit()
    await ctx.session.refresh(build)
    return BuildOut.model_validate(build)


@router.post("/{launch_id}/support", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def draft_replies(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    launch = await _get(ctx, launch_id)
    task = await launch_ops.request_support_replies(ctx.session, await _company(ctx), ctx.user_id, launch)
    await ctx.session.commit()
    return task


@router.post("/{launch_id}/review", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def review(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    launch = await _get(ctx, launch_id)
    task = await launch_ops.request_review(ctx.session, await _company(ctx), ctx.user_id, launch)
    await ctx.session.commit()
    return task


@router.get("/{launch_id}/preview")
async def preview(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)) -> dict[str, str]:
    """The landing page as it would be published now (for a sandboxed preview in the dashboard)."""
    launch = await _get(ctx, launch_id)
    if not launch.landing_copy:
        raise HTTPException(status.HTTP_409_CONFLICT, "The landing page has not been written yet")
    product = await ctx.session.get(Product, launch.product_id)
    page = render_index(launch.landing_copy, product_name=product.name, company_name=ctx.company.name,
                        contact_email=launch.contact_email, api_base=launch.api_base, site_key=launch.site_key,
                        app_live=launch.app_published_at is not None, api_key=launch.api_key,
                        offer=await live_site_offer(ctx.session, launch.id))
    light, dark = ACCENTS.get(str(launch.landing_copy.get("accent")), ACCENTS["indigo"])
    css = STYLE_CSS.replace("ACCENT_LIGHT", light).replace("ACCENT_DARK", dark)
    # Inline the stylesheet and drop the script: the preview frame is sandboxed and display only.
    page = page.replace('<link rel="stylesheet" href="style.css">', f"<style>{css}</style>")
    page = page.replace('<script src="site.js"></script>', "")
    page = page.replace("style-src 'self'", "style-src 'unsafe-inline'")
    return {"html": page}


@router.get("/{launch_id}/metrics")
async def launch_metrics(launch_id: uuid.UUID, days: int = Query(30, ge=7, le=180),
                         ctx: CompanyContext = Depends(company_context)) -> dict:
    return await metrics.launch_metrics(ctx.session, await _get(ctx, launch_id), days=days)


# --- waitlist ---------------------------------------------------------------------------------------------


@router.get("/{launch_id}/signups", response_model=list[SignupOut])
async def signups(launch_id: uuid.UUID, limit: int = Query(500, le=5000),
                  ctx: CompanyContext = Depends(company_context)):
    await _get(ctx, launch_id)
    return (await ctx.session.execute(
        select(WaitlistSignup).where(WaitlistSignup.launch_id == launch_id)
        .order_by(WaitlistSignup.created_at.desc()).limit(limit)
    )).scalars().all()


def _cell(value: object) -> str:
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text  # no spreadsheet formulas


@router.get("/{launch_id}/signups.csv")
async def export_signups(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)) -> Response:
    launch = await _get(ctx, launch_id)
    rows = (await ctx.session.execute(
        select(WaitlistSignup).where(WaitlistSignup.launch_id == launch_id).order_by(WaitlistSignup.created_at)
    )).scalars().all()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "message", "source", "signed_up_at", "consented_at", "consent_text", "reply_status"])
    for r in rows:
        writer.writerow([_cell(v) for v in (r.email, r.message, r.source, r.created_at.isoformat(),
                                            r.consented_at.isoformat(), r.consent_text, r.reply_status)])
    audit(ctx.session, action="waitlist.exported", company_id=ctx.company.id, actor_type="user",
          actor_id=ctx.user_id, actor_name="Owner", resource_type="launch", resource_id=launch.id,
          summary=f"Exported {len(rows)} waitlist signup(s)")
    await ctx.session.commit()
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="waitlist-{launch_id}.csv"',
                             "Cache-Control": "no-store"})


@router.delete("/{launch_id}/signups/{signup_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_signup(launch_id: uuid.UUID, signup_id: uuid.UUID,
                        ctx: CompanyContext = Depends(company_context)) -> Response:
    row = await ctx.session.get(WaitlistSignup, signup_id)
    if row is None or row.launch_id != launch_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Signup not found")
    await ctx.session.delete(row)  # its reply drafts go with it
    # The audit log is permanent, so it records that a signup was deleted but never the address.
    audit(ctx.session, action="waitlist.signup_deleted", company_id=ctx.company.id, actor_type="user",
          actor_id=ctx.user_id, actor_name="Owner", resource_type="launch", resource_id=launch_id,
          summary="Deleted a waitlist signup")
    await ctx.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- drafts -------------------------------------------------------------------------------------------------


async def _drafts_out(session: AsyncSession, rows: list[ContentDraft]) -> list[DraftOut]:
    ids = [r.signup_id for r in rows if r.signup_id]
    emails = dict((await session.execute(
        select(WaitlistSignup.id, WaitlistSignup.email).where(WaitlistSignup.id.in_(ids))
    )).all()) if ids else {}
    return [DraftOut.model_validate(r).model_copy(update={"recipient": emails.get(r.signup_id)}) for r in rows]


@router.get("/{launch_id}/drafts", response_model=list[DraftOut])
async def drafts(launch_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    await _get(ctx, launch_id)
    rows = (await ctx.session.execute(
        select(ContentDraft).where(ContentDraft.launch_id == launch_id).order_by(ContentDraft.created_at)
    )).scalars().all()
    return await _drafts_out(ctx.session, list(rows))


@router.patch("/{launch_id}/drafts/{draft_id}", response_model=DraftOut)
async def update_draft(launch_id: uuid.UUID, draft_id: uuid.UUID, body: DraftUpdate,
                       ctx: CompanyContext = Depends(company_context)):
    draft = await ctx.session.get(ContentDraft, draft_id, with_for_update=True)
    if draft is None or draft.launch_id != launch_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    if body.title is not None:
        draft.title = body.title
    if body.body is not None:
        draft.body = body.body
    if body.posted_url is not None:
        draft.posted_url = body.posted_url
    if body.status and body.status != draft.status:
        draft.status = body.status
        if body.status == "approved":
            draft.approved_at = now()
        if body.status == "posted":
            draft.approved_at = draft.approved_at or now()
            draft.posted_at = now()
            if draft.signup_id:
                signup = await ctx.session.get(WaitlistSignup, draft.signup_id)
                if signup is not None:
                    signup.reply_status = "replied"
        what = {"support_reply": "reply", "app_invite": "app invitation"}.get(
            draft.kind, f"{draft.channel.replace('_', ' ')} post")
        verb = {"approved": "Approved", "posted": "Marked as sent" if draft.channel == "email"
                else "Marked as posted", "discarded": "Discarded", "draft": "Reopened"}[body.status]
        audit(ctx.session, action=f"draft.{body.status}", company_id=ctx.company.id, actor_type="user",
              actor_id=ctx.user_id, actor_name="Owner", resource_type="content_draft", resource_id=draft.id,
              summary=f"{verb} the {what}{': ' + draft.title[:120] if draft.title else ''}")
    await ctx.session.commit()
    await ctx.session.refresh(draft)
    return (await _drafts_out(ctx.session, [draft]))[0]
