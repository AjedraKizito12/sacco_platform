from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.db import get_tenant_session
from app.main import app, lifespan
from app.modules.exports.beat import _process_for_schema

TEST_TENANT_SCHEMA = "tenant_test"
HEADERS = {"X-Tenant-Slug": "test-tenant"}


def _factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _make_tenant_session_override(engine: AsyncEngine):  # noqa: ANN202
    factory = _factory(engine)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(
                text(f"SET LOCAL search_path TO {TEST_TENANT_SCHEMA}, platform")
            )
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _override


@pytest.fixture
async def client(
    test_engine: AsyncEngine, tenant_actor_id: uuid.UUID
) -> AsyncGenerator[AsyncClient, None]:
    override = await _make_tenant_session_override(test_engine)
    app.dependency_overrides[get_tenant_session] = override
    async with lifespan(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.headers["X-Tenant-Slug"] = "test-tenant"
        c.headers["X-Tenant-Actor-ID"] = str(tenant_actor_id)
        yield c
    app.dependency_overrides.pop(get_tenant_session, None)
    async with _factory(test_engine)() as s:
        await s.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))
        await s.execute(
            text("DELETE FROM notification_deliveries WHERE notification_event_id IN "
                 "(SELECT id FROM notification_events WHERE event_code LIKE 'member_export%')")
        )
        await s.execute(
            text("DELETE FROM notification_events WHERE event_code LIKE 'member_export%'")
        )
        await s.execute(text("DELETE FROM member_exports"))
        await s.execute(text("DELETE FROM audit_log WHERE table_name = 'member_exports'"))
        await s.execute(text("DELETE FROM members WHERE member_number LIKE 'EXPTEST-%'"))
        await s.commit()


async def _seed_member(engine: AsyncEngine) -> uuid.UUID:
    member_id = uuid.uuid4()
    async with _factory(engine)() as s:
        await s.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))
        await s.execute(
            text(
                "INSERT INTO members "
                "(id, member_number, full_name, date_of_birth, gender, email, status, "
                " created_at, updated_at) "
                "VALUES (:id, :num, 'Ada Byte', '1990-01-01', 'female', "
                ":email, 'active', now(), now())"
            ),
            {
                "id": member_id,
                "num": f"EXPTEST-{member_id.hex[:8]}",
                "email": f"exptest-{member_id.hex[:8]}@example.com",
            },
        )
        await s.commit()
    return member_id


async def _seed_portal_member(engine: AsyncEngine) -> uuid.UUID:
    member_id = await _seed_member(engine)
    async with _factory(engine)() as s:
        await s.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))
        await s.execute(
            text("UPDATE members SET portal_enabled = true WHERE id = :id"),
            {"id": member_id},
        )
        await s.commit()
    return member_id


def _member_headers(member_id: uuid.UUID) -> dict[str, str]:
    return {**HEADERS, "X-Member-Actor-ID": str(member_id)}


async def test_operator_request_returns_202(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={"export_type": "full_record", "format": "csv"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued"
    assert body["status_url"].endswith(body["id"])


async def test_operator_bad_range_422(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={
            "export_type": "full_record", "format": "csv",
            "from_date": "2026-02-01", "to_date": "2026-01-01",
        },
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert r.status_code == 422, r.text


async def test_operator_download_after_process(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={"export_type": "full_record", "format": "csv"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    export_id = r.json()["id"]
    processed = await _process_for_schema(test_engine, TEST_TENANT_SCHEMA)
    assert processed >= 1
    d = await client.get(f"/exports/{export_id}/download", headers=HEADERS)
    assert d.status_code == 200, d.text
    assert d.headers["content-type"].startswith("text/csv")
    assert "attachment" in d.headers["content-disposition"]
    assert d.content[:3] == b"\xef\xbb\xbf"  # CSV BOM


async def test_download_before_ready_is_409(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={"export_type": "full_record", "format": "csv"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    export_id = r.json()["id"]
    d = await client.get(f"/exports/{export_id}/download", headers=HEADERS)
    assert d.status_code == 409, d.text


async def test_list_and_get(client: AsyncClient, test_engine: AsyncEngine) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={"export_type": "savings_statement", "format": "xlsx"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    export_id = r.json()["id"]
    lst = await client.get(f"/exports?member_id={member_id}", headers=HEADERS)
    assert lst.status_code == 200
    assert any(e["id"] == export_id for e in lst.json())
    got = await client.get(f"/exports/{export_id}", headers=HEADERS)
    assert got.status_code == 200
    assert got.json()["export_type"] == "savings_statement"


async def test_cancel_queued_204_then_cancel_again_409(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_member(test_engine)
    r = await client.post(
        f"/exports/members/{member_id}",
        json={"export_type": "full_record", "format": "csv"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    export_id = r.json()["id"]
    first = await client.delete(f"/exports/{export_id}", headers=HEADERS)
    assert first.status_code == 204, first.text
    # Cancelling a terminal (cancelled) export is a conflict.
    second = await client.delete(f"/exports/{export_id}", headers=HEADERS)
    assert second.status_code == 409, second.text


# ── Member self-service ──────────────────────────────────────────────────────


async def test_member_request_scoped_to_self(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_portal_member(test_engine)
    r = await client.post(
        "/member/exports",
        json={"export_type": "savings_statement", "format": "pdf"},
        headers={**_member_headers(member_id), "Idempotency-Key": uuid.uuid4().hex},
    )
    assert r.status_code == 202, r.text
    # The created export belongs to the member, requested by the member.
    got = await client.get(
        f"/member/exports/{r.json()['id']}", headers=_member_headers(member_id)
    )
    assert got.status_code == 200
    assert got.json()["member_id"] == str(member_id)


async def test_member_cannot_read_other_members_export(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    owner = await _seed_portal_member(test_engine)
    other = await _seed_portal_member(test_engine)
    # Owner creates an export (operator path to seed it).
    r = await client.post(
        f"/exports/members/{owner}",
        json={"export_type": "full_record", "format": "csv"},
        headers={**HEADERS, "Idempotency-Key": uuid.uuid4().hex},
    )
    export_id = r.json()["id"]
    # The other member must not see it — 404, never 403.
    resp = await client.get(
        f"/member/exports/{export_id}", headers=_member_headers(other)
    )
    assert resp.status_code == 404, resp.text


async def test_member_download_scoped(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    member_id = await _seed_portal_member(test_engine)
    r = await client.post(
        "/member/exports",
        json={"export_type": "full_record", "format": "csv"},
        headers={**_member_headers(member_id), "Idempotency-Key": uuid.uuid4().hex},
    )
    eid = r.json()["id"]
    await _process_for_schema(test_engine, TEST_TENANT_SCHEMA)
    d = await client.get(
        f"/member/exports/{eid}/download", headers=_member_headers(member_id)
    )
    assert d.status_code == 200, d.text
    assert "attachment" in d.headers["content-disposition"]
