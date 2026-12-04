"""Ship phase: once a launch shows real demand, the engineers build the product as a browser app and the platform
publishes it on the landing page's GitHub Pages site, under app/.

    (owner: build the app; gated on the waitlist's signup goal) ─→ build.plan (web) ─→ code.implement ─→ … ─→
    build.complete ─→ (owner approves shipping) ─→ app.publish ─→ app.check ─→ app.invite (first release only)

* The app build is an ordinary build (``Build.kind == "web_app"``) in the product's own repository: every file is
  under web/, every change is a pull request that must pass CI (unit tests plus the platform's check of the app's
  files) and the CTO's review, and merges need the owner's approval unless ``auto_merge`` is on.
* Starting the first app build needs the waitlist to have reached its signup goal; the owner can override that,
  and the override is recorded. Later app builds improve a live app and need a note saying what should change.
* Shipping needs the owner's approval unless the company enables ``auto_publish_app``. The platform, not the
  agents, publishes the app: it copies web/ into the site repository under a strict Content-Security-Policy
  (``app/launch/app_site.py``) and adds an "Open the app" button to the landing page.
* The Growth Director drafts the invitation to the waitlist. Nothing is emailed for the owner.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.build.github import FileWrite, GitHub
from app.config import get_settings
from app.launch.app_site import APP_DIR, AppRejected, build_app_files, publishable
from app.launch.site import render_site
from app.models import Approval, Build, Company, ContentDraft, Decision, Launch, Product, WaitlistSignup
from app.orchestration import outputs as o
from app.orchestration.build import ensure_engineer, github_token
from app.orchestration.engine import (
    Defer,
    Finalizer,
    LimitExceeded,
    TaskCancelled,
    TaskContext,
    TaskFailure,
    company_settings,
    create_approval,
    enqueue,
    find_agent,
    now,
    send_message,
)
from app.orchestration.launch import GROWTH, _finish, _guard_idle, _product_brief, tracked_link
from app.revenue.offers import live_site_offer

MAX_SOURCE_FILE_BYTES = 1_000_000
APP_WORK = ("building", "awaiting_approval", "publishing")


def app_url(site_url: str | None) -> str | None:
    if not site_url:
        return None
    return site_url.rstrip("/") + "/" + APP_DIR


async def _signups(session: AsyncSession, launch: Launch) -> int:
    return (await session.execute(
        select(func.count()).where(WaitlistSignup.launch_id == launch.id)
    )).scalar_one()


async def _mvp_build(session: AsyncSession, product: Product) -> Build | None:
    return (await session.execute(
        select(Build).where(Build.product_id == product.id, Build.kind == "mvp", Build.status == "completed",
                            Build.repo_full_name.is_not(None))
        .order_by(Build.completed_at.desc()).limit(1)
    )).scalar_one_or_none()


async def _create_app_build(session: AsyncSession, company: Company, user_id: uuid.UUID, launch: Launch,
                            product: Product, brief: str) -> Build:
    mvp = await _mvp_build(session, product)
    if mvp is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The product has no completed build to add the app to")
    build = Build(company_id=company.id, product_id=product.id, cycle_id=uuid.uuid4(), status="planning",
                  kind="web_app", brief=brief, stack="web", requested_repo_name=mvp.requested_repo_name,
                  repo_owner=mvp.repo_owner, private=mvp.private, repo_full_name=mvp.repo_full_name,
                  repo_url=mvp.repo_url, default_branch=mvp.default_branch, summary="", plan=[])
    session.add(build)
    await session.flush()
    await ensure_engineer(session, company)
    launch.app_status, launch.app_build_id = "building", build.id
    company.status, company.pause_reason, company.stage = "running", None, "shipping"
    company.current_cycle_id = build.cycle_id
    what = f"Plan the changes to the {product.name} app" if brief else f"Plan the {product.name} app"
    try:
        await enqueue(session, company=company, kind="build.plan", title=what, created_by_user_id=user_id,
                      cycle_id=build.cycle_id, priority=60, input={"build_id": str(build.id)})
    except LimitExceeded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return build


async def start_app_build(session: AsyncSession, company: Company, user_id: uuid.UUID, launch: Launch, *,
                          override: bool, brief: str) -> Build:
    """The owner asks the engineers to build the app (or, once it is live, to change it). A live app can still be
    changed after the waitlist closes, but not while a landing page revision is on its way."""
    first = launch.app_published_at is None
    if launch.published_at is None or launch.status not in (("live",) if first else ("live", "cancelled")):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "The landing page must be live, with its waitlist open, before the app is built" if first
                            else "Wait for the landing page revision to be published before changing the app")
    if launch.app_status in APP_WORK:
        raise HTTPException(status.HTTP_409_CONFLICT, "The app is already being built or published")
    await _guard_idle(session, company)
    product = await session.get(Product, launch.product_id, with_for_update=True)
    brief = brief.strip()
    signups = await _signups(session, launch)
    if first and signups < launch.signup_goal and not override:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"The waitlist has {signups} of its {launch.signup_goal} signup goal. Wait for the goal, "
                            "or choose to build the app anyway.")
    if not first and len(brief) < 3:
        raise HTTPException(422, "Say what should change in the app")
    build = await _create_app_build(session, company, user_id, launch, product, brief)
    if first:
        launch.app_gate = {"signups": signups, "goal": launch.signup_goal, "override": signups < launch.signup_goal,
                           "started_at": now().isoformat()}
        gate = (f"{signups} of {launch.signup_goal} waitlist signups"
                + (", before the goal: the owner chose to build it anyway" if signups < launch.signup_goal else ""))
        audit(session, action="app.build_started", company_id=company.id, actor_type="user", actor_id=user_id,
              actor_name="Owner", resource_type="build", resource_id=build.id,
              summary=f"Started building the {product.name} app ({gate})")
    else:
        audit(session, action="app.change_requested", company_id=company.id, actor_type="user", actor_id=user_id,
              actor_name="Owner", resource_type="build", resource_id=build.id,
              summary=f"Asked for changes to the {product.name} app: {brief[:150]}")
    return build


# --------------------------------------------------------------------------------- hooks from the build pipeline


async def app_build_complete(session: AsyncSession, ctx: TaskContext, company: Company, build: Build,
                             product: Product, merged: int) -> str:
    """Called when every work item of an app build is merged: ask to ship it (or ship it)."""
    launch = (await session.execute(
        select(Launch).where(Launch.app_build_id == build.id).with_for_update()
    )).scalar_one_or_none()
    if launch is None:
        raise TaskCancelled("The app build no longer belongs to a launch.")
    first = launch.app_published_at is None
    url = app_url(launch.site_url) or "the product's GitHub Pages site"
    session.add(Decision(
        company_id=company.id, agent_id=ctx.agent.id, task_id=ctx.task.id, decision_type="app_build_completed",
        title=f"{product.name}: app {'built' if first else 'changes built'}"[:255],
        rationale=f"All {len(build.plan)} work items were merged into {build.repo_full_name} (web/) after passing CI "
                  "and review.",
        decision={"repo": build.repo_full_name, "build_id": str(build.id), "pull_requests": merged},
    ))
    company.stage = "shipping"
    if company_settings(company).get("auto_publish_app"):
        launch.app_status = "publishing"
        await enqueue(session, company=company, kind="app.publish", title=f"Publish the {product.name} app",
                      cycle_id=build.cycle_id, created_by_agent=ctx.agent,
                      input={"launch_id": str(launch.id), "build_id": str(build.id)})
        return "Publishing it (automatic publishing is on)."
    launch.app_status = "awaiting_approval"
    company.status, company.pause_reason = "paused", "awaiting_owner"
    after = ("The landing page gets an \"Open the app\" button, and an invitation to the waitlist is drafted for "
             "you to send." if first else "The landing page keeps its \"Open the app\" button.")
    await create_approval(
        session, company=company, action_type="ship_app",
        title=(f"Ship the {product.name} app" if first else f"Publish the {product.name} app update")[:255],
        description=(f"All {len(build.plan)} work items are merged into {build.repo_full_name} (web/) after passing "
                     f"CI and {ctx.agent.name}'s review.\n\nApprove to publish it at {url}. It runs entirely in "
                     "visitors' browsers under a strict security policy: it can load only its own files and cannot "
                     f"send what people type to any server. {after}\n\nReject with a note to have the engineers "
                     "change it first, or without one to leave it unpublished for now."),
        payload={"launch_id": str(launch.id), "build_id": str(build.id), "repo": build.repo_full_name or ""},
        requested_by=ctx.agent, task_id=ctx.task.id,
    )
    return "Waiting for the owner's approval to ship it."


async def app_build_cancelled(session: AsyncSession, company: Company, build: Build) -> None:
    launch = (await session.execute(
        select(Launch).where(Launch.app_build_id == build.id).with_for_update()
    )).scalar_one_or_none()
    live = launch is not None and launch.app_published_at is not None
    if launch is not None and launch.app_status in APP_WORK:
        launch.app_status = "live" if live else "none"
    company.stage = "shipped" if live else "launched"


async def resolve_ship(session: AsyncSession, approval: Approval, company: Company, user_id: uuid.UUID,
                       approve: bool, note: str | None) -> None:
    payload = approval.action_payload or {}
    launch = await session.get(Launch, uuid.UUID(payload["launch_id"]), with_for_update=True)
    build = await session.get(Build, uuid.UUID(payload["build_id"]))
    if launch is None or build is None or launch.app_status != "awaiting_approval" or launch.app_build_id != build.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "This app is no longer waiting to be published")
    product = await session.get(Product, launch.product_id)
    live = launch.app_published_at is not None
    if approve:
        launch.app_status = "publishing"
        try:
            await enqueue(session, company=company, kind="app.publish", title=f"Publish the {product.name} app",
                          created_by_user_id=user_id, cycle_id=build.cycle_id,
                          input={"launch_id": str(launch.id), "build_id": str(build.id)})
        except LimitExceeded as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        return
    launch.app_status = "live" if live else "none"
    if note and note.strip():  # back to the engineers, with the owner's note as the brief
        await _create_app_build(session, company, user_id, launch, product, note.strip()[:2000])
        return
    company.status, company.pause_reason, company.current_cycle_id = "idle", None, None
    company.stage = "shipped" if live else "launched"


# -------------------------------------------------------------------------------------------------- tasks


async def _load(session: AsyncSession, ctx: TaskContext, lock: bool = False) -> tuple[Launch, Build]:
    launch = await session.get(Launch, uuid.UUID(ctx.task.input["launch_id"]), with_for_update=lock)
    build = await session.get(Build, uuid.UUID(ctx.task.input["build_id"]))
    if launch is None or build is None or launch.app_build_id != build.id or launch.app_status != "publishing":
        raise TaskCancelled("The app is no longer being published.")
    return launch, build


async def _next(session: AsyncSession, ctx: TaskContext, company: Company, launch: Launch, build: Build, kind: str,
                title: str, delay: float = 0) -> None:
    await enqueue(session, company=company, kind=kind, title=title, cycle_id=company.current_cycle_id or build.cycle_id,
                  created_by_agent=ctx.agent, input={"launch_id": str(launch.id), "build_id": str(build.id)},
                  run_after=now() + timedelta(seconds=delay) if delay else None)


async def app_publish(ctx: TaskContext) -> Finalizer:
    async with ctx.session() as session:
        launch, build = await _load(session, ctx)
        product = await session.get(Product, launch.product_id)
        token = await github_token(session, ctx.company)
        offer = await live_site_offer(session, launch.id)
    async with GitHub(token) as gh:
        source_sha = await gh.branch_sha(build.repo_full_name, build.default_branch)
        if source_sha is None:
            raise TaskFailure(f"{build.repo_full_name} has no {build.default_branch} branch to publish the app from.")
        sources: dict[str, str] = {}
        for entry in await gh.tree(build.repo_full_name, source_sha):
            if not publishable(entry["path"]):
                continue
            if entry.get("size", 0) > MAX_SOURCE_FILE_BYTES:
                raise TaskFailure(f"{entry['path']} is larger than {MAX_SOURCE_FILE_BYTES} bytes.")
            text = await gh.blob_text(build.repo_full_name, entry["sha"])
            if text is None:
                raise TaskFailure(f"{entry['path']} is not a text file; the app can publish only text files.")
            sources[entry["path"]] = text
        try:
            app_files = build_app_files(sources, api_base=launch.api_base, site_key=launch.site_key,
                                        api_key=launch.api_key)
        except AppRejected as exc:
            raise TaskFailure(f"{exc} Ask for changes to the app, then publish again.") from exc
        site_files = render_site(launch.landing_copy, product_name=product.name, company_name=ctx.company.name,
                                 contact_email=launch.contact_email, api_base=launch.api_base,
                                 site_key=launch.site_key, site_url=launch.site_url, app_live=True,
                                 api_key=launch.api_key, offer=offer)
        site_repo = launch.repo_full_name
        branch = (await gh.get_repo(site_repo)).get("default_branch") or "main"
        head = await gh.branch_sha(site_repo, branch)
        existing = {e["path"] for e in await gh.tree(site_repo, head)}
        stale = sorted(p for p in existing if p.startswith(APP_DIR) and p not in app_files)
        writes = ([FileWrite(path, text) for path, text in {**site_files, **app_files}.items()]
                  + [FileWrite(path, None) for path in stale])
        sha = await gh.commit_files(site_repo, branch=branch, base_sha=head, files=writes,
                                    message=f"Publish the app from {build.repo_full_name}@{source_sha[:7]} (ACOS)",
                                    create_branch=False)
        if await gh.get_pages(site_repo) is not None:
            await gh.request_pages_build(site_repo)

    async def finalize(session: AsyncSession) -> dict:
        company = await session.get(Company, ctx.company.id, with_for_update=True)
        record, record_build = await _load(session, ctx, lock=True)
        record.app_commit, record.app_source_sha, record.app_files = sha, source_sha, sorted(app_files)
        audit(session, action="app.deployed", company_id=company.id, actor_type="agent", actor_id=ctx.agent.id,
              actor_name=ctx.agent.name, resource_type="launch", resource_id=record.id,
              summary=f"Pushed the {product.name} app ({len(app_files)} files from "
                      f"{build.repo_full_name}@{source_sha[:7]}) to {site_repo}; GitHub Pages is building it")
        await _next(session, ctx, company, record, record_build, "app.check",
                    "Wait for GitHub Pages to publish the app", delay=get_settings().pages_poll_seconds)
        return {"summary": f"Pushed the app to {site_repo}", "files": len(app_files), "commit": sha,
                "removed": len(stale)}

    return finalize


async def app_check(ctx: TaskContext) -> Finalizer:
    settings = get_settings()
    async with ctx.session() as session:
        launch, _ = await _load(session, ctx)
        token = await github_token(session, ctx.company)
    async with GitHub(token) as gh:
        pages_build = await gh.latest_pages_build(launch.repo_full_name)
        pages = await gh.get_pages(launch.repo_full_name)
    state = (pages_build or {}).get("status")
    commit = (pages_build or {}).get("commit")
    if state == "errored":
        message = ((pages_build or {}).get("error") or {}).get("message") or "no details"
        raise TaskFailure(f"GitHub Pages could not build {launch.repo_full_name}: {message}")
    if not (state == "built" and commit in (None, launch.app_commit)):
        if (now() - ctx.task.created_at).total_seconds() / 60 <= settings.pages_timeout_minutes:
            raise Defer(settings.pages_poll_seconds, "GitHub Pages to publish the app")
        if state != "built":
            raise TaskFailure(f"GitHub Pages did not publish {launch.repo_full_name} within "
                              f"{settings.pages_timeout_minutes:g} minutes (last status: {state or 'none'}).")
    site_url = (pages or {}).get("html_url") or launch.site_url

    async def finalize(session: AsyncSession) -> dict:
        company = await session.get(Company, ctx.company.id, with_for_update=True)
        record, build = await _load(session, ctx, lock=True)
        product = await session.get(Product, record.product_id, with_for_update=True)
        first = record.app_published_at is None
        url = app_url(site_url)
        stamp = now()  # one timestamp, so a first release reads as published, not also updated
        record.site_url, record.app_url, record.app_status = site_url, url, "live"
        record.app_updated_at = stamp
        product.status, company.stage = "shipped", "shipped"
        audit(session, action="app.published", company_id=company.id, actor_type="agent", actor_id=ctx.agent.id,
              actor_name=ctx.agent.name, resource_type="launch", resource_id=record.id,
              summary=f"The {product.name} app is {'live' if first else 'updated'} at {url}")
        session.add(Decision(
            company_id=company.id, agent_id=ctx.agent.id, task_id=ctx.task.id,
            decision_type="app_shipped" if first else "app_updated",
            title=f"{product.name} app is {'live' if first else 'updated'}"[:255],
            rationale=f"Published from {build.repo_full_name}@{(record.app_source_sha or '')[:7]} to "
                      f"{record.repo_full_name} with GitHub Pages. App opens are counted anonymously from now on.",
            decision={"app_url": url, "source": build.repo_full_name, "commit": record.app_source_sha},
        ))
        ceo = await find_agent(session, company.id, "ceo")
        send_message(session, company_id=company.id, task_id=ctx.task.id, message_type="completion_report",
                     sender=ctx.agent.id, recipient=ceo.id,
                     payload={"summary": f"The {product.name} app is {'live' if first else 'updated'} at {url}."})
        if first:
            record.app_published_at = stamp
            await _next(session, ctx, company, record, build, "app.invite",
                        f"Draft the invitation to the {product.name} waitlist")
        else:
            await _finish(session, ctx, company)
        return {"summary": f"Live at {url}", "app_url": url}

    return finalize


async def app_invite(ctx: TaskContext) -> Finalizer:
    async with ctx.session() as session:
        launch = await session.get(Launch, uuid.UUID(ctx.task.input["launch_id"]))
        if launch is None or launch.app_status != "live":
            raise TaskCancelled("The app is not live.")
        build = await session.get(Build, uuid.UUID(ctx.task.input["build_id"]))
        product = await session.get(Product, launch.product_id)
        signups = await _signups(session, launch)
    features = "\n".join(f"- {item.get('title')}: {item.get('description')}" for item in (build.plan or []))
    invite = await ctx.ask(
        "app.invite",
        f"{_product_brief(product)}\nUpdate: the first version of the app is now live, free, in early access. It runs "
        f"in the browser and keeps people's data on their own device.\n\nWhat it does (the build's work items):\n"
        f"{features}\n\nLanding page headline: {launch.landing_copy.get('headline', '')}\n\nTask: write one short "
        f"invitation email to the {signups} people on the waitlist, who agreed to hear about {product.name}. Put "
        "{link} where the app link goes. Say honestly what works today and what does not yet, and invite them to "
        "reply with feedback. Plain text, signed by the team. No invented numbers or testimonials.",
        o.AppInvite, effort="low", max_tokens=3000, hints={"product_name": product.name, "signups": signups},
    )

    async def finalize(session: AsyncSession) -> dict:
        company = await session.get(Company, ctx.company.id, with_for_update=True)
        record = await session.get(Launch, launch.id, with_for_update=True)
        link = tracked_link(record.app_url or "", "waitlist")
        body = invite.body.replace("{link}", link) if "{link}" in invite.body else f"{invite.body}\n\n{link}"
        notes = (f"{invite.notes}\n\nSend it from your own email with the recipients in BCC, or import the waitlist "
                 "CSV into your mailing tool. Everyone on the list agreed to be emailed about the product.").strip()
        session.add(ContentDraft(
            company_id=company.id, launch_id=record.id, kind="app_invite", channel="email",
            target=f"{signups} waitlist signup{'' if signups == 1 else 's'}", title=invite.subject[:300], body=body,
            notes=notes, link=link, created_by_agent_id=ctx.agent.id,
        ))
        audit(session, action="app.invite_drafted", company_id=company.id, actor_type="agent", actor_id=ctx.agent.id,
              actor_name=ctx.agent.name, resource_type="launch", resource_id=record.id,
              summary=f"Drafted the invitation to the {product.name} waitlist for the owner to send")
        await _finish(session, ctx, company)
        return {"summary": invite.summary, "recipients": signups}

    return finalize


def ship_kinds(task_kind: type) -> list[Any]:
    return [
        task_kind("app.publish", "cto", "Publish the app on the product's GitHub Pages site.", app_publish,
                  ["App files copied under a strict security policy", "Landing page links to the app"]),
        task_kind("app.check", "cto", "Wait until GitHub Pages has published the app.", app_check, ["App live"]),
        task_kind("app.invite", GROWTH[0], "Draft the invitation to the waitlist.", app_invite,
                  ["Honest about what works", "Drafted, not sent"]),
    ]
