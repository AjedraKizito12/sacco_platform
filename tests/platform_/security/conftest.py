"""Shared fixtures for the Phase 9 security module tests.

Uses the `async_sessionmaker(test_engine)` + explicit commit + cleanup
pattern (mirrors tests/platform_/ops/), NOT the shared rolled-back
`platform_session` fixture, which breaks with asyncpg "another operation is
in progress" once a test commits.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.db import get_platform_session
from app.main import app, lifespan
from app.platform_.models import PlatformUser


@pytest.fixture
def session_factory(test_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(test_engine, expire_on_commit=False)


@pytest.fixture
async def platform_user_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[uuid.UUID, None]:
    """Insert a minimal PlatformUser row and yield its id.

    `SecurityIncident.created_by_platform_user_id` carries a real FK to
    `platform.platform_users(id)` (unlike `BackupVerification.requested_by`,
    which has no FK), so a random UUID won't satisfy the constraint — an
    actual row is needed. Dependent incidents must be deleted by the test
    before this fixture's teardown runs.
    """
    now = datetime.now(UTC)
    async with session_factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        user = PlatformUser(
            email=f"security-{uuid.uuid4().hex[:8]}@test.example",
            full_name="Security Tester",
            is_active=True,
            role="support",
            created_at=now,
            updated_at=now,
        )
        s.add(user)
        await s.flush()
        user_id = user.id
    try:
        yield user_id
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(
                text("DELETE FROM platform.platform_users WHERE id = :id"),
                {"id": user_id},
            )



@asynccontextmanager
async def rolled_back_session(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A platform session in one transaction, rolled back on exit.

    Deliberately a context manager opened INSIDE the test body, not a yield
    fixture: async fixtures run on the session event loop while tests run on
    their own, so a connection opened in a fixture and used in the test hits
    asyncpg's "another operation is in progress". Service methods only flush,
    so the rollback leaves no rows behind.
    """
    async with factory() as s:
        await s.begin()
        await s.execute(text("SET LOCAL search_path TO platform"))
        s.sync_session.info["is_platform"] = True
        try:
            yield s
        finally:
            await s.rollback()


# ── API-test helpers (Task 5) — mirrors tests/platform_/ops/test_api.py ─────


def _make_platform_session_override(engine: AsyncEngine):  # type: ignore[no-untyped-def]
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(text("SET LOCAL search_path TO platform"))
            session.sync_session.info["is_platform"] = True
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _override


@pytest.fixture
async def client(test_engine: AsyncEngine) -> AsyncGenerator[AsyncClient, None]:
    app.dependency_overrides[get_platform_session] = _make_platform_session_override(
        test_engine
    )
    try:
        async with lifespan(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            yield c
    except Exception:  # noqa: BLE001, S110
        # Lifespan shutdown runs on the session event loop after the test's
        # loop has closed ("Event loop is closed"); same as ops/test_api.py.
        # Test failures are never routed through fixture teardown, so this
        # cannot mask a failing assertion.
        pass
    finally:
        app.dependency_overrides.pop(get_platform_session, None)


async def _create_platform_user(
    factory: async_sessionmaker[AsyncSession], *, role: str
) -> PlatformUser:
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        u = PlatformUser(
            email=f"sec-{role}-{uuid.uuid4().hex[:8]}@test.example",
            full_name="Security API Tester",
            is_active=True,
            is_superuser=role == "superuser",
            role=role,
            created_at=now,
            updated_at=now,
        )
        s.add(u)
    return u


def _hdr(actor_id: uuid.UUID) -> dict[str, str]:
    return {"X-Platform-Actor-ID": str(actor_id)}


async def _cleanup_users(
    factory: async_sessionmaker[AsyncSession],
    user_ids: list[uuid.UUID],
    scan_ids: list[uuid.UUID] | None = None,
) -> None:
    """Delete only the rows a test created (incidents first — FK to users)."""
    async with factory() as s, s.begin():
        if scan_ids:
            await s.execute(
                text("DELETE FROM platform.dependency_scan_results WHERE id = ANY(:ids)"),
                {"ids": scan_ids},
            )
        if user_ids:
            await s.execute(
                text(
                    "DELETE FROM platform.security_incidents "
                    "WHERE created_by_platform_user_id = ANY(:ids)"
                ),
                {"ids": user_ids},
            )
            await s.execute(
                text("DELETE FROM platform.platform_users WHERE id = ANY(:ids)"),
                {"ids": user_ids},
            )
