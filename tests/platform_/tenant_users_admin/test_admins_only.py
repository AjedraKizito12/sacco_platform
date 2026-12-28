"""The platform sets up and restores a SACCO's admin, and nothing else."""
from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _ensure_test_tenant,
    _seed_platform_user,
    _seed_tenant_user,
    _tenant_session,
    platform_db_override,
    platform_headers,
)


async def test_platform_cannot_see_or_change_ordinary_staff(test_engine: AsyncEngine) -> None:
    seeded = Seeded()
    try:
        tenant = await _ensure_test_tenant(test_engine, seeded=seeded)
        hdr = platform_headers(
            await _seed_platform_user(test_engine, role="superuser", seeded=seeded)
        )
        admin = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        manager = await _seed_tenant_user(
            test_engine, TEST_TENANT_SCHEMA, seeded=seeded, is_admin=False
        )
        base = f"/platform/tenants/{tenant.id}/users"
        async with platform_db_override(test_engine), _client() as c:
            ids = {u["id"] for u in (await c.get(base, headers=hdr)).json()}
            assert str(admin) in ids, "positive control"
            assert str(manager) not in ids
            assert (await c.get(f"{base}/{admin}", headers=hdr)).status_code == 200
            for method, path, body in (
                ("GET", f"{base}/{manager}", None),
                ("PATCH", f"{base}/{manager}", {"full_name": "x"}),
                ("POST", f"{base}/{manager}/password-reset", None),
            ):
                r = await c.request(method, path, json=body, headers=hdr)
                assert r.status_code == 404, f"{method} {path}: {r.text}"
    finally:
        await seeded.cleanup(test_engine)


async def test_platform_only_creates_admins_and_the_sacco_is_told(
    test_engine: AsyncEngine,
) -> None:
    seeded = Seeded()
    created = None
    try:
        tenant = await _ensure_test_tenant(test_engine, seeded=seeded)
        hdr = platform_headers(
            await _seed_platform_user(test_engine, role="admin", seeded=seeded)
        )
        existing = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        base = f"/platform/tenants/{tenant.id}/users"
        person = {"email": f"{uuid.uuid4().hex[:8]}@test.example", "full_name": "New Admin"}
        async with platform_db_override(test_engine), _client() as c:
            r = await c.post(base, json={**person, "is_admin": False}, headers=hdr)
            assert r.status_code == 422, "asking for ordinary staff must not create an admin"
            r = await c.post(base, json=person, headers=hdr)
            assert r.status_code == 201, r.text
            created = r.json()["user"]["id"]
            assert r.json()["user"]["is_admin"] is True
            r = await c.patch(f"{base}/{created}", json={"is_admin": False}, headers=hdr)
            assert r.status_code == 422, r.text
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            told = await s.scalar(
                text(
                    "SELECT count(*) FROM notification_events WHERE recipient_user_id = :u "
                    "AND event_code = 'platform_admin_change'"
                ),
                {"u": existing},
            )
        assert told == 1
    finally:
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            await s.execute(text("DELETE FROM notification_events"))
            await s.execute(text("DELETE FROM tenant_users WHERE id = :i"), {"i": created})
        await seeded.cleanup(test_engine)


async def test_a_sacco_cannot_be_created_without_an_admin(test_engine: AsyncEngine) -> None:
    seeded = Seeded()
    try:
        hdr = platform_headers(
            await _seed_platform_user(test_engine, role="superuser", seeded=seeded)
        )
        async with platform_db_override(test_engine), _client() as c:
            r = await c.post(
                "/platform/tenants", json={"slug": "no-admin", "name": "N"}, headers=hdr
            )
        assert r.status_code == 422, r.text
        assert r.json()["detail"][0]["loc"] == ["body", "admin_email"]
    finally:
        await seeded.cleanup(test_engine)
