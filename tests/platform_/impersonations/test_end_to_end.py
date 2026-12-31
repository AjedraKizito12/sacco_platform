"""Support access from request to end, over HTTP: the SACCO admin decides, the
visitor can only look, and access stops at once when it expires or is ended.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.db import get_platform_session, get_tenant_session
from app.main import app, lifespan
from app.platform_.models import PlatformUser, Tenant
from tests.platform_.impersonations.helpers import REASON, seed_sacco_admin
from tests.security.conftest import operator_headers, platform_headers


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


def _make_tenant_session_override(engine: AsyncEngine, schema: str):  # type: ignore[no-untyped-def]
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(
                text(f"SET LOCAL search_path TO {schema}, platform")
            )
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _override


@pytest.fixture
async def client(test_engine: AsyncEngine) -> AsyncGenerator[AsyncClient, None]:
    app.dependency_overrides[get_platform_session] = (
        _make_platform_session_override(test_engine)
    )
    app.dependency_overrides[get_tenant_session] = (
        _make_tenant_session_override(test_engine, "tenant_test")
    )
    try:
        async with lifespan(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            yield c
    except Exception:  # noqa: BLE001, S110 — see comment below
        # Redis-pool teardown sometimes raises when the asyncio transport
        # was created in a sibling loop; the functional test has already
        # passed by this point. Swallow so pytest doesn't report a teardown
        # error.
        pass
    finally:
        app.dependency_overrides.pop(get_platform_session, None)
        app.dependency_overrides.pop(get_tenant_session, None)


async def _seed_signing_key(factory: async_sessionmaker[AsyncSession]) -> None:
    from app.modules.iam.keys.service import KeyService, clear_key_caches

    clear_key_caches()
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        await KeyService(s).generate_and_insert(audience="tenant")


async def _seed_platform_actors(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[PlatformUser, PlatformUser, Tenant]:
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        maker = PlatformUser(
            email=f"maker-{uuid.uuid4().hex[:6]}@test.example",
            full_name="Jane Maker", is_active=True, is_superuser=True,
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        )
        checker = PlatformUser(
            email=f"checker-{uuid.uuid4().hex[:6]}@test.example",
            full_name="Pat Checker", is_active=True, is_superuser=True,
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        )
        tenant = Tenant(
            slug="test-tenant", schema_name="tenant_test", name="T",
            is_active=True,
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        )
        s.add_all([maker, checker, tenant])
    return maker, checker, tenant


async def _cleanup_all(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        await s.execute(text("DELETE FROM platform.support_access_requests"))
        await s.execute(text("DELETE FROM platform.support_impersonations"))
        await s.execute(text("DELETE FROM platform.approval_actions"))
        await s.execute(text("DELETE FROM platform.approval_requests"))
        await s.execute(text("DELETE FROM platform.outbox_events"))
        await s.execute(text("DELETE FROM platform.tenants"))
        await s.execute(text("DELETE FROM platform.platform_users"))
        await s.execute(text("DELETE FROM platform.audit_log"))
        await s.execute(text("DELETE FROM platform.jwt_signing_keys"))
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO tenant_test, platform"))
        await s.execute(text("DELETE FROM members"))
        await s.execute(text("DELETE FROM notification_events"))
        await s.execute(text("DELETE FROM tenant_sessions"))
        await s.execute(text("DELETE FROM tenant_users"))
        await s.execute(text("DELETE FROM audit_log"))


async def _shadow_id(factory: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    async with factory() as s:
        await s.execute(text("SET LOCAL search_path TO tenant_test, platform"))
        found: uuid.UUID = await s.scalar(
            text("SELECT id FROM tenant_users WHERE impersonation_id IS NOT NULL")
        )
        return found


async def _open_support_session(
    client: AsyncClient,
    factory: async_sessionmaker[AsyncSession],
    maker: PlatformUser,
    tenant: Tenant,
    admin_h: dict[str, str],
) -> tuple[str, dict[str, str]]:
    """Returns (support session id, headers acting as the visitor)."""
    sub = await client.post(
        "/platform/impersonations",
        json={"tenant_id": str(tenant.id), "reason": REASON},
        headers=platform_headers(maker.id),
    )
    assert sub.status_code == 202, sub.text
    seen = await client.get("/support-access", headers=admin_h)
    assert [r["reason"] for r in seen.json()["requests"]] == [REASON]
    assert seen.json()["requests"][0]["requested_by_name"] == maker.full_name
    ok = await client.post(
        f"/support-access/requests/{sub.json()['id']}/approve", headers=admin_h
    )
    assert ok.status_code == 200, ok.text
    imp_id = ok.json()["impersonation_id"]
    mint = await client.post(
        f"/platform/impersonations/{imp_id}/mint-tenant-token",
        headers=platform_headers(maker.id),
    )
    assert mint.status_code == 200, mint.text
    return imp_id, operator_headers(await _shadow_id(factory), tenant.slug)


async def test_visitor_can_look_but_not_change_anything(
    test_engine: AsyncEngine, client: AsyncClient,
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    await _seed_signing_key(factory)
    maker, _checker, tenant = await _seed_platform_actors(factory)
    admin_h = operator_headers((await seed_sacco_admin(factory)).id, tenant.slug)
    member = {"full_name": "Mary", "date_of_birth": "1990-01-01", "gender": "female"}
    try:
        _imp, visitor = await _open_support_session(client, factory, maker, tenant, admin_h)
        assert (await client.get("/members", headers=visitor)).status_code == 200
        r = await client.post("/members", json=member, headers=visitor)
        assert r.status_code == 403, r.text
        assert "view-only" in r.json()["detail"]
        r = await client.post("/members", json=member, headers=admin_h)
        assert r.status_code == 201, "positive control: the SACCO itself can"
    finally:
        await _cleanup_all(factory)


async def test_access_stops_when_time_is_up(
    test_engine: AsyncEngine, client: AsyncClient,
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    await _seed_signing_key(factory)
    maker, _checker, tenant = await _seed_platform_actors(factory)
    admin_h = operator_headers((await seed_sacco_admin(factory)).id, tenant.slug)
    try:
        _imp, visitor = await _open_support_session(client, factory, maker, tenant, admin_h)
        assert (await client.get("/members", headers=visitor)).status_code == 200
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "UPDATE platform.support_impersonations "
                    "SET expires_at = now() - interval '1 second'"
                )
            )
        assert (await client.get("/members", headers=visitor)).status_code == 401
    finally:
        await _cleanup_all(factory)


async def test_sacco_admin_can_end_access_early(
    test_engine: AsyncEngine, client: AsyncClient,
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    await _seed_signing_key(factory)
    maker, _checker, tenant = await _seed_platform_actors(factory)
    admin_h = operator_headers((await seed_sacco_admin(factory)).id, tenant.slug)
    try:
        imp_id, visitor = await _open_support_session(client, factory, maker, tenant, admin_h)
        listed = await client.get("/support-access", headers=admin_h)
        assert [x["id"] for x in listed.json()["sessions"]] == [imp_id]
        r = await client.post(f"/support-access/sessions/{imp_id}/end", headers=admin_h)
        assert r.status_code == 204, r.text
        assert (await client.get("/members", headers=visitor)).status_code in (401, 403)
        mint = await client.post(
            f"/platform/impersonations/{imp_id}/mint-tenant-token",
            headers=platform_headers(maker.id),
        )
        assert mint.status_code == 410
    finally:
        await _cleanup_all(factory)


@pytest.mark.real_permissions
async def test_only_the_sacco_admin_decides(
    test_engine: AsyncEngine, client: AsyncClient,
) -> None:
    from tests.security.conftest import Seeded, _seed_tenant_user

    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    maker, checker, tenant = await _seed_platform_actors(factory)
    admin_h = operator_headers((await seed_sacco_admin(factory)).id, tenant.slug)
    manager = await _seed_tenant_user(
        test_engine, "tenant_test", seeded=Seeded(), is_admin=False
    )
    try:
        sub = await client.post(
            "/platform/impersonations",
            json={"tenant_id": str(tenant.id), "reason": REASON},
            headers=platform_headers(maker.id),
        )
        url = f"/support-access/requests/{sub.json()['id']}"
        r = await client.post(f"{url}/approve", headers=operator_headers(manager, tenant.slug))
        assert r.status_code == 403
        # The old route in: a platform approval request a colleague could sign off.
        r = await client.post(
            "/platform/approvals",
            json={
                "operation_type": "platform.start_impersonation",
                "payload": {
                    "platform_user_id": str(maker.id),
                    "tenant_id": str(tenant.id),
                    "reason": REASON,
                },
            },
            headers=platform_headers(checker.id),
        )
        assert r.status_code == 400, r.text

        assert (await client.post(f"{url}/reject", headers=admin_h)).status_code == 200
        r = await client.post(f"{url}/approve", headers=admin_h)
        assert r.status_code == 409, "a rejected request can't be approved later"
        async with factory() as s:
            assert await s.scalar(text("SELECT count(*) FROM platform.support_impersonations")) == 0
    finally:
        await _cleanup_all(factory)
