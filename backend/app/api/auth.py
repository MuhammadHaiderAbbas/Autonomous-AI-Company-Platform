from __future__ import annotations

import hmac
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.config import get_settings
from app.db import Scope, set_scope
from app.deps import get_current_user_id, get_db, user_session
from app.models import User
from app.schemas import Credentials, LoginRequest, TokenResponse, UserOut
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/registration")
async def registration_info(session: AsyncSession = Depends(get_db)) -> dict:
    """Whether a new account can be created, and whether it needs the registration code."""
    settings = get_settings()
    user_count = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    return {"open": user_count == 0 or settings.allow_registration, "code_required": bool(settings.registration_code)}


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: Credentials, session: AsyncSession = Depends(get_db)) -> TokenResponse:
    settings = get_settings()
    user_count = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    if user_count > 0 and not settings.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed on this platform")
    if settings.registration_code and not hmac.compare_digest(
            (body.registration_code or "").encode(), settings.registration_code.encode()):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A valid registration code is required to create an account")
    user = User(email=body.email.lower(), password_hash=hash_password(body.password))
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists") from exc
    await set_scope(session, Scope(user_id=user.id))
    audit(session, action="user.registered", company_id=None, actor_type="user", actor_id=user.id,
          actor_name=user.email, resource_type="user", resource_id=user.id, summary="Account created")
    await session.commit()
    return TokenResponse(access_token=create_access_token(user.id))


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_db)) -> TokenResponse:
    user = (await session.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=UserOut)
async def me(
    session: AsyncSession = Depends(user_session), user_id: uuid.UUID = Depends(get_current_user_id)
) -> User:
    return await session.get(User, user_id)
