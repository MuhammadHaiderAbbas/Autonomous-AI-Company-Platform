"""FastAPI dependencies: database sessions, authentication and company scoping."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Scope, new_session, set_scope
from app.models import Company, User
from app.security import decode_access_token


async def get_db() -> AsyncIterator[AsyncSession]:
    """An unscoped session (only for authentication endpoints)."""
    async with new_session() as session:
        yield session


def _bearer_token(authorization: str | None, access_token: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return access_token


async def get_current_user_id(
    authorization: str | None = Header(default=None),
    access_token: str | None = Query(default=None, include_in_schema=False),
) -> uuid.UUID:
    token = _bearer_token(authorization, access_token)
    user_id = decode_access_token(token) if token else None
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return user_id


async def user_session(user_id: uuid.UUID = Depends(get_current_user_id)) -> AsyncIterator[AsyncSession]:
    """A session scoped to the authenticated user: only that user's companies are visible."""
    async with new_session(Scope(user_id=user_id)) as session:
        user = await session.get(User, user_id)
        if user is None or not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
        yield session


@dataclass
class CompanyContext:
    session: AsyncSession
    company: Company
    user_id: uuid.UUID


async def company_context(
    company_id: uuid.UUID,
    session: AsyncSession = Depends(user_session),
    user_id: uuid.UUID = Depends(get_current_user_id),
) -> CompanyContext:
    """Verify the user owns the company, then narrow the session to that single company."""
    company = (await session.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if company is None:
        # Row-level security hides other owners' companies, so they look exactly like missing ones.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    await set_scope(session, Scope(user_id=user_id, company_id=company_id))
    return CompanyContext(session=session, company=company, user_id=user_id)
