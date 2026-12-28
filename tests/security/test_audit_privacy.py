"""What the activity logs may show: never a password hash, and on the platform
side never a member's personal details."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.audit.models import TenantAuditLog
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.members.models import Member
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _ensure_test_tenant,
    _seed_platform_user,
    _seed_tenant_user,
    _tenant_session,
    operator_headers,
    platform_db_override,
    platform_headers,
    tenant_db_override,
)

HASH = "$argon2id$not-a-real-hash"


async def _clear(engine: AsyncEngine) -> None:
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        await s.execute(text("DELETE FROM audit_log"))


async def test_password_hashes_are_never_written_to_the_log(test_engine: AsyncEngine) -> None:
    seeded = Seeded()
    try:
        uid = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            user = await s.get(TenantUser, uid)
            assert user is not None
            user.hashed_password = HASH
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            rows = (
                await s.execute(
                    text("SELECT before_state, after_state FROM audit_log WHERE record_id = :i"),
                    {"i": uid},
                )
            ).all()
        assert len(rows) == 2, "positive control: insert and update are both logged"
        for states in rows:
            for state in filter(None, states):
                assert "hashed_password" not in state
    finally:
        await _clear(test_engine)
        await seeded.cleanup(test_engine)


async def test_hashes_already_in_old_rows_are_not_shown(test_engine: AsyncEngine) -> None:
    seeded = Seeded()
    try:
        tenant = await _ensure_test_tenant(test_engine, seeded=seeded)
        op = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        boss = await _seed_platform_user(test_engine, role="admin", seeded=seeded)
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            s.add(
                TenantAuditLog(
                    table_name="tenant_users",
                    record_id=op,
                    operation="update",
                    actor_type="system",
                    before_state={"hashed_password": HASH, "full_name": "Before"},
                    after_state={"hashed_password": HASH, "full_name": "After"},
                    occurred_at=datetime.now(UTC),
                )
            )
        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            for url, hdr in (
                ("/audit-log", operator_headers(op)),
                (f"/platform/tenants/{tenant.id}/audit-log", platform_headers(boss)),
            ):
                r = await c.get(url, headers=hdr)
                assert r.status_code == 200, r.text
                assert "After" in r.text, f"positive control: {url}"
                assert "hashed_password" not in r.text
                assert HASH not in r.text
    finally:
        await _clear(test_engine)
        await seeded.cleanup(test_engine)


async def test_platform_log_view_hides_members_but_the_sacco_sees_them(
    test_engine: AsyncEngine,
) -> None:
    seeded = Seeded()
    try:
        tenant = await _ensure_test_tenant(test_engine, seeded=seeded)
        op = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        boss = await _seed_platform_user(test_engine, role="superuser", seeded=seeded)
        email = f"private-{uuid.uuid4().hex[:6]}@test.example"
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            m = Member(
                member_number=f"P-{uuid.uuid4().hex[:6]}",
                full_name="Private Person",
                date_of_birth=date(1990, 1, 1),
                gender="other",
                email=email,
                status="active",
            )
            s.add(m)
            await s.flush()
            seeded.track(m)
            s.add(  # what a member's own sign-in leaves behind
                TenantAuditLog(
                    table_name="member_sessions",
                    record_id=m.id,
                    operation="login_success",
                    actor_type="member",
                    actor_id=m.id,
                    actor_label=email,
                    after_state={"email": email},
                    occurred_at=datetime.now(UTC),
                )
            )
        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            own = await c.get("/audit-log", headers=operator_headers(op))
            assert "Private Person" in own.text, "positive control"
            assert email in own.text, "positive control"

            r = await c.get(
                f"/platform/tenants/{tenant.id}/audit-log", headers=platform_headers(boss)
            )
            assert r.status_code == 200, r.text
            by_table = {i["table_name"]: i for i in r.json()["items"]}
            assert "Private Person" not in r.text
            assert email not in r.text
            assert by_table["members"]["after_state"] is None
            assert by_table["members"]["details_hidden"] is True
            assert by_table["member_sessions"]["actor_label"] is None
            # Staff accounts stay readable: the platform looks after the admin.
            assert by_table["tenant_users"]["details_hidden"] is False
            assert json.dumps(by_table["tenant_users"]["after_state"]) != "null"
    finally:
        await _clear(test_engine)
        await seeded.cleanup(test_engine)
