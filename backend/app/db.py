"""Database engine, sessions and tenant scoping.

Every session carries a *scope* in ``session.info["scope"]``. Whenever the session starts a
transaction, the scope is written into transaction-local PostgreSQL settings
(``app.user_id``, ``app.company_id``, ``app.system``, ``app.site_key``). The row-level security policies created
by the migrations read those settings, so a query can only see rows of the companies its
scope allows, even if application code forgets a ``WHERE company_id = ...`` filter.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.config import get_settings

_SET_SCOPE_SQL = text(
    "SELECT set_config('app.user_id', :user_id, true), "
    "set_config('app.company_id', :company_id, true), "
    "set_config('app.system', :system, true), "
    "set_config('app.site_key', :site_key, true)"
)


@dataclass(frozen=True)
class Scope:
    user_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    system: bool = False
    # A public landing-page request: may read only the launch with this key (see migration 0003).
    site_key: str | None = None

    def params(self) -> dict[str, str]:
        return {
            "user_id": str(self.user_id) if self.user_id else "",
            "company_id": str(self.company_id) if self.company_id else "",
            "system": "on" if self.system else "off",
            "site_key": self.site_key or "",
        }


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        url = get_settings().async_database_url
        connect_args = {"statement_cache_size": 0} if "prepared_statement_cache_size=0" in url else {}
        _engine = create_async_engine(url, pool_pre_ping=True, connect_args=connect_args)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


def new_session(scope: Scope | None = None) -> AsyncSession:
    """Create a session bound to a tenant scope. Use as ``async with new_session(scope) as s``."""
    get_engine()
    assert _sessionmaker is not None
    session = _sessionmaker()
    session.info["scope"] = scope or Scope()
    return session


async def set_scope(session: AsyncSession, scope: Scope) -> None:
    """Change the scope of a session, including its current transaction if one is open."""
    session.info["scope"] = scope
    if session.in_transaction():
        await session.execute(_SET_SCOPE_SQL, scope.params())


@event.listens_for(Session, "after_begin")
def _apply_scope_on_begin(session: Session, transaction, connection) -> None:  # noqa: ANN001
    scope: Scope = session.info.get("scope") or Scope()
    connection.execute(_SET_SCOPE_SQL, scope.params())
