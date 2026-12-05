"""DATABASE_SCHEMA (app/db.py): every connection keeps ACOS's schema, whatever its first transaction does."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db import create_engine_for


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
