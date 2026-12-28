"""/staff: the SACCO admin manages the SACCO's own staff."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.modules.iam.reset_tokens import verify_reset_token
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _seed_tenant_user,
    _tenant_session,
    operator_headers,
    tenant_db_override,
)


@dataclass
class Ctx:
    c: AsyncClient
    engine: AsyncEngine
    seeded: Seeded
    admin: uuid.UUID
    manager: uuid.UUID

    @property
    def admin_h(self) -> dict[str, str]:
        return operator_headers(self.admin)

    @property
    def manager_h(self) -> dict[str, str]:
        return operator_headers(self.manager)


@asynccontextmanager
async def _ctx(engine: AsyncEngine) -> AsyncIterator[Ctx]:
    """A SACCO whose only staff are one admin and one account manager."""
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        await s.execute(text("DELETE FROM tenant_users"))
    seeded = Seeded()
    try:
        admin = await _seed_tenant_user(engine, TEST_TENANT_SCHEMA, seeded=seeded)
        manager = await _seed_tenant_user(
            engine, TEST_TENANT_SCHEMA, seeded=seeded, is_admin=False
        )
        async with tenant_db_override(engine, TEST_TENANT_SCHEMA), _client() as c:
            yield Ctx(c, engine, seeded, admin, manager)
    finally:
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            await s.execute(text("DELETE FROM tenant_sessions"))
            await s.execute(text("DELETE FROM notification_events"))
            await s.execute(text("DELETE FROM tenant_users"))


def _new(**over: object) -> dict[str, object]:
    return {
        "email": f"new-{uuid.uuid4().hex[:8]}@test.example",
        "full_name": "New Person",
        **over,
    }


async def test_admin_adds_an_account_manager_and_gets_a_set_password_code(
    test_engine: AsyncEngine,
) -> None:
    async with _ctx(test_engine) as x:
        r = await x.c.post("/staff", json=_new(), headers=x.admin_h)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["user"]["is_admin"] is False
        claims = verify_reset_token(body["password_reset_token"], get_settings().app_secret_key)
        assert claims["sub"] == body["user"]["id"]
        listed = await x.c.get("/staff", headers=x.admin_h)
        assert body["user"]["id"] in {u["id"] for u in listed.json()}


async def test_duplicate_email_is_a_conflict(test_engine: AsyncEngine) -> None:
    async with _ctx(test_engine) as x:
        person = _new()
        assert (await x.c.post("/staff", json=person, headers=x.admin_h)).status_code == 201
        r = await x.c.post("/staff", json=person, headers=x.admin_h)
        assert r.status_code == 409, r.text


async def test_account_manager_cannot_use_any_staff_route(test_engine: AsyncEngine) -> None:
    async with _ctx(test_engine) as x:
        for method, path, body in (
            ("GET", "/staff", None),
            ("POST", "/staff", _new()),
            ("GET", f"/staff/{x.admin}", None),
            ("PATCH", f"/staff/{x.manager}", {"is_admin": True}),
            ("POST", f"/staff/{x.admin}/password-reset", None),
        ):
            r = await x.c.request(method, path, json=body, headers=x.manager_h)
            assert r.status_code == 403, f"{method} {path}: {r.status_code} {r.text}"
        r = await x.c.get(f"/staff/{x.manager}", headers=x.admin_h)
        assert r.json()["is_admin"] is False


async def test_the_only_admin_cannot_be_demoted_or_deactivated(
    test_engine: AsyncEngine,
) -> None:
    async with _ctx(test_engine) as x:
        for change in ({"is_admin": False}, {"is_active": False}):
            r = await x.c.patch(f"/staff/{x.admin}", json=change, headers=x.admin_h)
            assert r.status_code == 409, r.text
        r = await x.c.get(f"/staff/{x.admin}", headers=x.admin_h)
        assert (r.json()["is_admin"], r.json()["is_active"]) == (True, True)


async def test_two_admins_demoting_each_other_at_once_leaves_one(
    test_engine: AsyncEngine,
) -> None:
    async with _ctx(test_engine) as x:
        second = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=x.seeded)
        results = await asyncio.gather(
            x.c.patch(f"/staff/{second}", json={"is_admin": False}, headers=x.admin_h),
            x.c.patch(
                f"/staff/{x.admin}", json={"is_admin": False}, headers=operator_headers(second)
            ),
        )
        assert sorted(r.status_code for r in results) in ([200, 403], [200, 409])


async def test_deactivating_someone_signs_them_out(test_engine: AsyncEngine) -> None:
    from app.modules.iam.sessions.models import TenantSession

    async with _ctx(test_engine) as x:
        now = datetime.now(UTC)
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            sess = TenantSession(
                tenant_user_id=x.manager,
                jti=uuid.uuid4().hex,
                created_at=now,
                last_used_at=now,
                expires_at=now + timedelta(hours=1),
            )
            s.add(sess)
            await s.flush()
            sess_id = sess.id
        r = await x.c.patch(f"/staff/{x.manager}", json={"is_active": False}, headers=x.admin_h)
        assert r.status_code == 200, r.text
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            row = await s.get(TenantSession, sess_id)
            assert row is not None
            assert row.revoked_at is not None


async def test_support_shadow_users_are_not_staff(test_engine: AsyncEngine) -> None:
    async with _ctx(test_engine) as x:
        shadow = await _seed_tenant_user(
            test_engine, TEST_TENANT_SCHEMA, seeded=x.seeded, impersonation_id=uuid.uuid4()
        )
        listed = await x.c.get("/staff", headers=x.admin_h)
        assert str(shadow) not in {u["id"] for u in listed.json()}
        for method, path, body in (
            ("GET", f"/staff/{shadow}", None),
            ("PATCH", f"/staff/{shadow}", {"is_active": True}),
            ("POST", f"/staff/{shadow}/password-reset", None),
        ):
            r = await x.c.request(method, path, json=body, headers=x.admin_h)
            assert r.status_code == 404, f"{method} {path}"
