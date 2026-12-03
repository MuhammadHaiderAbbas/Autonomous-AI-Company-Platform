"""Build phase endpoints: the owner's GitHub connection, and starting, watching and cancelling builds."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.build.github import GitHub, GitHubError
from app.crypto import encrypt, hint
from app.deps import CompanyContext, company_context, get_current_user_id, user_session
from app.models import Build, Integration, Product, PullRequest
from app.orchestration import lifecycle
from app.schemas import BuildCreate, BuildOut, GitHubConnect, IntegrationOut, PullRequestOut

integrations = APIRouter(prefix="/integrations", tags=["integrations"])
builds = APIRouter(prefix="/companies/{company_id}/builds", tags=["builds"])

CLASSIC_SCOPES = ("repo", "workflow")


async def _github(session: AsyncSession, user_id: uuid.UUID) -> Integration | None:
    query = select(Integration).where(Integration.owner_id == user_id, Integration.provider == "github")
    return (await session.execute(query)).scalar_one_or_none()


def _out(row: Integration | None, warnings: list[str] | None = None) -> IntegrationOut:
    if row is None:
        return IntegrationOut(connected=False)
    return IntegrationOut(connected=True, account_login=row.account_login, token_hint=row.token_hint,
                          updated_at=row.updated_at, warnings=warnings or [])


@integrations.get("/github", response_model=IntegrationOut)
async def github_status(session: AsyncSession = Depends(user_session),
                        user_id: uuid.UUID = Depends(get_current_user_id)):
    return _out(await _github(session, user_id))


@integrations.put("/github", response_model=IntegrationOut)
async def connect_github(body: GitHubConnect, session: AsyncSession = Depends(user_session),
                         user_id: uuid.UUID = Depends(get_current_user_id)):
    """Check the token against GitHub, then store it encrypted. The token is never returned."""
    token = body.token.strip()
    try:
        async with GitHub(token) as gh:
            viewer, scopes = await gh.viewer_with_scopes()
    except GitHubError as exc:
        if exc.status == 401:
            raise HTTPException(422, "GitHub rejected this token. Check that it is complete and not expired.") \
                from exc
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not verify the token: {exc}") from exc
    warnings = []
    if scopes is not None:  # classic tokens report their scopes; fine-grained tokens do not
        missing = [s for s in CLASSIC_SCOPES if s not in scopes]
        if missing:
            warnings.append(f"This classic token is missing the {', '.join(missing)} scope(s); builds will fail "
                            "until you add them.")
    row = await _github(session, user_id)
    if row is None:
        row = Integration(owner_id=user_id, provider="github", account_login="", token_ciphertext="")
        session.add(row)
    row.account_login = str(viewer.get("login", ""))[:255]
    row.token_ciphertext = encrypt(token, bound_to=str(user_id))
    row.token_hint = hint(token)
    audit(session, action="integration.connected", company_id=None, actor_type="user", actor_id=user_id,
          actor_name="Owner", resource_type="integration", summary=f"Connected GitHub as {row.account_login}")
    await session.commit()
    await session.refresh(row)
    return _out(row, warnings)


@integrations.delete("/github", response_model=IntegrationOut)
async def disconnect_github(session: AsyncSession = Depends(user_session),
                            user_id: uuid.UUID = Depends(get_current_user_id)):
    row = await _github(session, user_id)
    if row is not None:
        await session.delete(row)
        audit(session, action="integration.disconnected", company_id=None, actor_type="user", actor_id=user_id,
              actor_name="Owner", resource_type="integration", summary="Disconnected GitHub")
        await session.commit()
    return _out(None)


async def _build_out(session: AsyncSession, rows: list[Build]) -> list[BuildOut]:
    if not rows:
        return []
    prs = (await session.execute(
        select(PullRequest).where(PullRequest.build_id.in_([b.id for b in rows]))
        .order_by(PullRequest.item_index, PullRequest.created_at)
    )).scalars().all()
    by_build: dict[uuid.UUID, list[PullRequestOut]] = {}
    for pr in prs:
        by_build.setdefault(pr.build_id, []).append(PullRequestOut.model_validate(pr))
    return [BuildOut.model_validate(b).model_copy(update={"pull_requests": by_build.get(b.id, [])}) for b in rows]


@builds.get("", response_model=list[BuildOut])
async def list_builds(ctx: CompanyContext = Depends(company_context)):
    rows = (await ctx.session.execute(select(Build).order_by(Build.created_at.desc()))).scalars().all()
    return await _build_out(ctx.session, list(rows))


@builds.get("/{build_id}", response_model=BuildOut)
async def get_build(build_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    row = await ctx.session.get(Build, build_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Build not found")
    return (await _build_out(ctx.session, [row]))[0]


@builds.post("", response_model=BuildOut, status_code=status.HTTP_201_CREATED)
async def start_build(body: BuildCreate, ctx: CompanyContext = Depends(company_context)):
    s = ctx.session
    if await _github(s, ctx.company.owner_id) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect GitHub under Integrations before starting a build")
    product = await s.get(Product, body.product_id, with_for_update=True)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    company = await s.get(type(ctx.company), ctx.company.id, with_for_update=True)
    build = await lifecycle.start_build(s, company, ctx.user_id, product=product, repo_name=body.repo_name,
                                        repo_owner=body.repo_owner, private=body.private)
    await s.commit()
    await s.refresh(build)
    return (await _build_out(s, [build]))[0]


@builds.post("/{build_id}/cancel", response_model=BuildOut)
async def cancel_build(build_id: uuid.UUID, ctx: CompanyContext = Depends(company_context)):
    s = ctx.session
    build = await s.get(Build, build_id, with_for_update=True)
    if build is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Build not found")
    company = await s.get(type(ctx.company), ctx.company.id, with_for_update=True)
    await lifecycle.cancel_build(s, company, ctx.user_id, build)
    await s.commit()
    await s.refresh(build)
    return (await _build_out(s, [build]))[0]
