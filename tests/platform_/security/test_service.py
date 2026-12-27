"""SecurityService tests (Phase 9 Task 4)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform_.security.service import IncidentNotFound, SecurityService
from tests.platform_.security.conftest import rolled_back_session

# Far-future timestamps so committed rows from other suites can't outrank them.
_T1 = datetime(2099, 1, 1, tzinfo=UTC)
_T2 = datetime(2099, 1, 2, tzinfo=UTC)


async def test_record_scan_persists_row(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        row = await svc.record_scan(
            ecosystem="python",
            tool="pip-audit",
            vulnerability_count=1,
            findings=[{"package": "x"}],
            scanned_at=datetime.now(UTC),
        )
        assert row.id is not None
        assert row.findings == [{"package": "x"}]


async def test_latest_scan_returns_most_recent(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        await svc.record_scan(
            ecosystem="python", tool="pip-audit", vulnerability_count=1, findings=[], scanned_at=_T1
        )
        newest = await svc.record_scan(
            ecosystem="python", tool="pip-audit", vulnerability_count=2, findings=[], scanned_at=_T2
        )
        latest = await svc.latest_scan("python")
        assert latest is not None
        assert latest.id == newest.id


async def test_latest_scan_none_for_unknown_ecosystem(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with rolled_back_session(session_factory) as db:
        assert await SecurityService(db).latest_scan("no-such-ecosystem") is None


async def test_list_scans_filters_by_ecosystem_newest_first(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        eco = f"test-{uuid.uuid4().hex[:8]}"
        older = await svc.record_scan(
            ecosystem=eco, tool="t", vulnerability_count=0, findings=[], scanned_at=_T1
        )
        newer = await svc.record_scan(
            ecosystem=eco, tool="t", vulnerability_count=0, findings=[], scanned_at=_T2
        )
        rows = await svc.list_scans(ecosystem=eco)
        assert [r.id for r in rows] == [newer.id, older.id]
        assert [r.id for r in await svc.list_scans(ecosystem=eco, limit=1)] == [newer.id]


async def test_create_incident_defaults_status_open(
    session_factory: async_sessionmaker[AsyncSession], platform_user_id: uuid.UUID
) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        incident = await svc.create_incident(
            title="t",
            severity="high",
            description="d",
            detected_at=datetime.now(UTC),
            created_by=platform_user_id,
        )
        assert incident.status == "open"
        assert incident.created_by_platform_user_id == platform_user_id


async def test_update_incident_status_transition(
    session_factory: async_sessionmaker[AsyncSession], platform_user_id: uuid.UUID
) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        incident = await svc.create_incident(
            title="t",
            severity="low",
            description="d",
            detected_at=datetime.now(UTC),
            created_by=platform_user_id,
        )
        updated = await svc.update_incident(
            incident.id, status="resolved", resolved_at=datetime.now(UTC)
        )
        assert updated.status == "resolved"
        assert updated.resolved_at is not None
        assert updated.description == "d"  # untouched fields stay as-is


async def test_list_incidents_filters_by_status(
    session_factory: async_sessionmaker[AsyncSession], platform_user_id: uuid.UUID
) -> None:
    async with rolled_back_session(session_factory) as db:
        svc = SecurityService(db)
        a = await svc.create_incident(
            title="a", severity="low", description="d",
            detected_at=datetime.now(UTC), created_by=platform_user_id,
        )
        b = await svc.create_incident(
            title="b", severity="low", description="d",
            detected_at=datetime.now(UTC), created_by=platform_user_id,
        )
        await svc.update_incident(b.id, status="investigating")
        open_ids = {i.id for i in await svc.list_incidents(status="open")}
        investigating_ids = {i.id for i in await svc.list_incidents(status="investigating")}
        assert a.id in open_ids and b.id not in open_ids
        assert b.id in investigating_ids


async def test_get_incident_unknown_id_returns_none(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with rolled_back_session(session_factory) as db:
        assert await SecurityService(db).get_incident(uuid.uuid4()) is None


async def test_update_incident_unknown_id_raises(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with rolled_back_session(session_factory) as db:
        with pytest.raises(IncidentNotFound):
            await SecurityService(db).update_incident(uuid.uuid4(), status="closed")
