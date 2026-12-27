"""Model round-trip tests for the Phase 9 security module."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.platform_.security.models import DependencyScanResult, SecurityIncident


async def test_insert_and_read_dependency_scan_result(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        row = DependencyScanResult(
            ecosystem="python",
            tool="pip-audit",
            vulnerability_count=2,
            findings=[
                {
                    "package": "aiohttp",
                    "advisory_id": "PYSEC-2026-2097",
                    "fix_versions": ["3.13.4"],
                }
            ],
            scanned_at=datetime.now(UTC),
        )
        s.add(row)
        await s.flush()
        row_id = row.id
    try:
        async with session_factory() as s:
            await s.execute(text("SET LOCAL search_path TO platform"))
            fetched = await s.get(DependencyScanResult, row_id)
            assert fetched is not None
            assert fetched.vulnerability_count == 2
            assert fetched.findings[0]["package"] == "aiohttp"
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(
                text("DELETE FROM platform.dependency_scan_results WHERE id = :id"),
                {"id": row_id},
            )


async def test_insert_security_incident_and_audit_row(
    session_factory: async_sessionmaker[AsyncSession], platform_user_id: uuid.UUID
) -> None:
    from app.core.audit.models import PlatformAuditLog

    async with session_factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        incident = SecurityIncident(
            title="Test incident",
            severity="high",
            description="...",
            detected_at=datetime.now(UTC),
            created_by_platform_user_id=platform_user_id,
        )
        s.add(incident)
        await s.flush()
        incident_id = incident.id
    try:
        async with session_factory() as s:
            await s.execute(text("SET LOCAL search_path TO platform"))
            audit_rows = (
                await s.execute(
                    select(PlatformAuditLog).where(PlatformAuditLog.record_id == incident_id)
                )
            ).scalars().all()
            assert len(audit_rows) == 1
            assert audit_rows[0].operation == "insert"
    finally:
        async with session_factory() as s, s.begin():
            await s.execute(
                text("DELETE FROM platform.security_incidents WHERE id = :id"),
                {"id": incident_id},
            )
