"""Integration tests for /platform/security/* (Phase 9 Task 5).

Gates: CurrentSupport for every GET, CurrentAdmin for incident POST/PATCH.
Stub platform auth (X-Platform-Actor-ID) via the shared `client` fixture.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.audit.models import PlatformAuditLog
from app.platform_.security.models import DependencyScanResult
from tests.platform_.security.conftest import _cleanup_users, _create_platform_user, _hdr

_INCIDENT = {
    "title": "t",
    "severity": "low",
    "description": "d",
    "detected_at": "2026-01-01T00:00:00Z",
}


async def test_get_dependencies_requires_auth(client: AsyncClient) -> None:
    # Stub auth (test suite): a missing actor header is a 422 (pinned in
    # tests/platform_/test_auth.py); an unknown actor is a 401. In JWT mode a
    # missing bearer token is a 401.
    r = await client.get("/platform/security/dependencies")
    assert r.status_code == 422
    r = await client.get("/platform/security/dependencies", headers=_hdr(uuid.uuid4()))
    assert r.status_code == 401


async def test_get_dependencies_returns_scans_newest_first(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    eco = f"test-{uuid.uuid4().hex[:8]}"
    async with factory() as s, s.begin():
        older = DependencyScanResult(
            ecosystem=eco, tool="pip-audit", vulnerability_count=1,
            findings=[{"package": "x", "description": "<img src=x onerror=alert(1)>"}],
            scanned_at=datetime(2099, 1, 1, tzinfo=UTC),
        )
        newer = DependencyScanResult(
            ecosystem=eco, tool="pip-audit", vulnerability_count=0, findings=[],
            scanned_at=datetime(2099, 1, 2, tzinfo=UTC),
        )
        s.add_all([older, newer])
    try:
        r = await client.get(
            "/platform/security/dependencies",
            params={"ecosystem": eco},
            headers=_hdr(support.id),
        )
        assert r.status_code == 200
        body = r.json()
        assert [row["id"] for row in body] == [str(newer.id), str(older.id)]
        assert body[0]["ecosystem"] == eco
        # Finding text is passed through verbatim as data; escaping is the portal's job.
        assert body[1]["findings"][0]["description"] == "<img src=x onerror=alert(1)>"

        r = await client.get(
            "/platform/security/dependencies",
            params={"ecosystem": eco, "limit": 1},
            headers=_hdr(support.id),
        )
        assert [row["id"] for row in r.json()] == [str(newer.id)]
    finally:
        await _cleanup_users(factory, [support.id], [older.id, newer.id])


async def test_get_dependencies_rejects_out_of_range_limit(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    try:
        for bad in (0, 101):
            r = await client.get(
                "/platform/security/dependencies",
                params={"limit": bad},
                headers=_hdr(support.id),
            )
            assert r.status_code == 422
    finally:
        await _cleanup_users(factory, [support.id])


async def test_list_incidents_requires_auth(client: AsyncClient) -> None:
    # Stub auth (test suite): a missing actor header is a 422 (pinned in
    # tests/platform_/test_auth.py); an unknown actor is a 401. In JWT mode a
    # missing bearer token is a 401.
    r = await client.get("/platform/security/incidents")
    assert r.status_code == 422
    r = await client.get("/platform/security/incidents", headers=_hdr(uuid.uuid4()))
    assert r.status_code == 401


async def test_create_incident_requires_admin_not_support(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    try:
        r = await client.post(
            "/platform/security/incidents", headers=_hdr(support.id), json=_INCIDENT
        )
        assert r.status_code == 403
    finally:
        await _cleanup_users(factory, [support.id])


async def test_admin_can_create_incident(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    try:
        r = await client.post(
            "/platform/security/incidents",
            headers=_hdr(admin.id),
            json={**_INCIDENT, "severity": "high"},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "open"
        assert body["severity"] == "high"
        # created_by comes from the authenticated caller, never the request body.
        assert body["created_by_platform_user_id"] == str(admin.id)
    finally:
        await _cleanup_users(factory, [admin.id])


async def test_create_incident_rejects_invalid_severity(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    try:
        r = await client.post(
            "/platform/security/incidents",
            headers=_hdr(admin.id),
            json={**_INCIDENT, "severity": "catastrophic"},
        )
        assert r.status_code == 422
    finally:
        await _cleanup_users(factory, [admin.id])


async def test_get_unknown_incident_returns_404(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    try:
        r = await client.get(
            f"/platform/security/incidents/{uuid.uuid4()}", headers=_hdr(support.id)
        )
        assert r.status_code == 404
    finally:
        await _cleanup_users(factory, [support.id])


async def test_support_can_read_incident_list_and_detail(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    support = await _create_platform_user(factory, role="support")
    try:
        created = (
            await client.post(
                "/platform/security/incidents", headers=_hdr(admin.id), json=_INCIDENT
            )
        ).json()
        r = await client.get(
            f"/platform/security/incidents/{created['id']}", headers=_hdr(support.id)
        )
        assert r.status_code == 200
        assert r.json()["title"] == "t"

        r = await client.get(
            "/platform/security/incidents",
            params={"status": "open"},
            headers=_hdr(support.id),
        )
        assert r.status_code == 200
        assert created["id"] in {i["id"] for i in r.json()}

        r = await client.get(
            "/platform/security/incidents",
            params={"status": "closed"},
            headers=_hdr(support.id),
        )
        assert created["id"] not in {i["id"] for i in r.json()}

        r = await client.get(
            "/platform/security/incidents",
            params={"status": "bogus"},
            headers=_hdr(support.id),
        )
        assert r.status_code == 422
    finally:
        await _cleanup_users(factory, [admin.id, support.id])


async def test_admin_patch_updates_status_and_audits(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    try:
        created = (
            await client.post(
                "/platform/security/incidents", headers=_hdr(admin.id), json=_INCIDENT
            )
        ).json()
        r = await client.patch(
            f"/platform/security/incidents/{created['id']}",
            headers=_hdr(admin.id),
            json={"status": "resolved", "resolved_at": "2026-01-02T00:00:00Z"},
        )
        assert r.status_code == 200
        assert r.json()["status"] == "resolved"
        assert r.json()["resolved_at"] is not None
        assert r.json()["description"] == "d"

        async with factory() as s:
            ops = (
                await s.execute(
                    select(PlatformAuditLog.operation)
                    .where(PlatformAuditLog.record_id == uuid.UUID(created["id"]))
                    .order_by(PlatformAuditLog.occurred_at)
                )
            ).scalars().all()
        assert list(ops) == ["insert", "update"]
    finally:
        await _cleanup_users(factory, [admin.id])


async def test_support_cannot_patch_incident(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    support = await _create_platform_user(factory, role="support")
    try:
        created = (
            await client.post(
                "/platform/security/incidents", headers=_hdr(admin.id), json=_INCIDENT
            )
        ).json()
        r = await client.patch(
            f"/platform/security/incidents/{created['id']}",
            headers=_hdr(support.id),
            json={"status": "closed"},
        )
        assert r.status_code == 403
    finally:
        await _cleanup_users(factory, [admin.id, support.id])


async def test_patch_unknown_incident_returns_404(
    test_engine: AsyncEngine, client: AsyncClient
) -> None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    try:
        r = await client.patch(
            f"/platform/security/incidents/{uuid.uuid4()}",
            headers=_hdr(admin.id),
            json={"status": "closed"},
        )
        assert r.status_code == 404
    finally:
        await _cleanup_users(factory, [admin.id])
