"""DATABASE_SCHEMA (app/db.py): every connection keeps ACOS's schema, whatever its first transaction does."""

from __future__ import annotations

import re
import uuid

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db import create_engine_for, new_session


@pytest.fixture
async def schema(monkeypatch):
    name = f"acos_schema_{uuid.uuid4().hex[:8]}"
    settings = get_settings()
    admin = create_engine_for(settings.async_database_url)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {name}"))
        await conn.execute(text(f"CREATE TABLE {name}.schema_probe (id int)"))
        await conn.execute(text(f"INSERT INTO {name}.schema_probe VALUES (1)"))
    monkeypatch.setattr(settings, "database_schema", name)
    try:
        yield name
    finally:
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {name} CASCADE"))
        await admin.dispose()


async def test_the_schema_survives_a_rolled_back_first_transaction(schema):
    engine = create_engine_for(get_settings().async_database_url, pool_size=1, max_overflow=0)
    try:
        # A read-only request: its transaction is rolled back when the connection goes back to the pool.
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT current_schema()")) == schema
            await conn.rollback()
        # The same pooled connection, next request.
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT current_schema()")) == schema
            assert await conn.scalar(text("SELECT id FROM schema_probe")) == 1
    finally:
        await engine.dispose()


# Supabase's API connections load the safeupdate extension: an UPDATE or DELETE without WHERE fails there, also inside
# a function, though plain PostgreSQL (and these tests' database) accepts it. So check the functions' code instead.
_WRITE_RE = re.compile(
    r"(?<!\bDO\s)\b(UPDATE\s+(?:ONLY\s+)?[\w.\"]+\s+(?:AS\s+\w+\s+|\w+\s+)?SET\b"
    r"|DELETE\s+FROM\s+(?:ONLY\s+)?[\w.\"]+)",
    re.IGNORECASE,
)


def unsafe_writes(source: str) -> list[str]:
    """UPDATE and DELETE statements in a function body that have no WHERE clause."""
    code = re.sub(r"--[^\n]*", "", source)
    found = []
    for match in _WRITE_RE.finditer(code):
        statement = code[match.start():].split(";", 1)[0]
        if not re.search(r"\bWHERE\b", statement, re.IGNORECASE):
            found.append(" ".join(statement.split())[:120])
    return found


def test_unsafe_write_detection():
    assert unsafe_writes("BEGIN UPDATE runner_state SET woken_at = now(); END") == [
        "UPDATE runner_state SET woken_at = now()"]
    assert unsafe_writes("DELETE FROM rate_limits;") == ["DELETE FROM rate_limits"]
    assert unsafe_writes("UPDATE runner_state SET woken_at = now() WHERE id;") == []
    assert unsafe_writes("SELECT * INTO s FROM runner_state FOR UPDATE; -- UPDATE x SET y = 1;") == []
    assert unsafe_writes("INSERT INTO t VALUES (1) ON CONFLICT (k) DO UPDATE SET n = t.n + 1;") == []


async def test_no_function_updates_or_deletes_without_where():
    async with new_session() as session:
        rows = (await session.execute(text("""
            SELECT n.nspname || '.' || p.proname, p.prosrc
            FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            JOIN pg_language l ON l.oid = p.prolang
            WHERE l.lanname IN ('plpgsql', 'sql')
              AND (n.nspname = current_schema() OR (n.nspname = 'public' AND p.proname LIKE 'acos%'))
              AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
        """))).all()
    assert len(rows) > 10  # the migrations' functions are there
    problems = {name: found for name, source in rows if (found := unsafe_writes(source))}
    assert problems == {}
