"""SecurityService — dependency-scan telemetry + security-incident log.

The ONLY app-side writer of `platform.dependency_scan_results` (via
`record_scan`, called by the `scan_dependencies` beat) and of
`platform.security_incidents`. Incident inserts/updates are audited via
`AuditableMixin`; there is no maker-checker on incident CRUD.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.platform_.security.models import DependencyScanResult, SecurityIncident

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class IncidentNotFound(Exception):
    """No security incident with the given id."""


class SecurityService:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    # ── dependency scans ─────────────────────────────────────────────────

    async def record_scan(
        self,
        *,
        ecosystem: str,
        tool: str,
        vulnerability_count: int,
        findings: list[dict[str, Any]],
        scanned_at: datetime,
    ) -> DependencyScanResult:
        row = DependencyScanResult(
            ecosystem=ecosystem,
            tool=tool,
            vulnerability_count=vulnerability_count,
            findings=findings,
            scanned_at=scanned_at,
        )
        self._db.add(row)
        await self._db.flush()
        await self._db.refresh(row)
        return row

    async def list_scans(
        self, *, ecosystem: str | None = None, limit: int = 20
    ) -> list[DependencyScanResult]:
        q = select(DependencyScanResult)
        if ecosystem is not None:
            q = q.where(DependencyScanResult.ecosystem == ecosystem)
        q = q.order_by(DependencyScanResult.scanned_at.desc()).limit(limit)
        return list((await self._db.execute(q)).scalars())

    async def latest_scan(self, ecosystem: str) -> DependencyScanResult | None:
        rows = await self.list_scans(ecosystem=ecosystem, limit=1)
        return rows[0] if rows else None

    # ── incidents ────────────────────────────────────────────────────────

    async def create_incident(
        self,
        *,
        title: str,
        severity: str,
        description: str,
        detected_at: datetime,
        created_by: uuid.UUID,
    ) -> SecurityIncident:
        incident = SecurityIncident(
            title=title,
            severity=severity,
            status="open",
            description=description,
            detected_at=detected_at,
            created_by_platform_user_id=created_by,
        )
        self._db.add(incident)
        await self._db.flush()
        await self._db.refresh(incident)
        return incident

    async def list_incidents(self, *, status: str | None = None) -> list[SecurityIncident]:
        q = select(SecurityIncident)
        if status is not None:
            q = q.where(SecurityIncident.status == status)
        q = q.order_by(SecurityIncident.detected_at.desc())
        return list((await self._db.execute(q)).scalars())

    async def get_incident(self, incident_id: uuid.UUID) -> SecurityIncident | None:
        return await self._db.get(SecurityIncident, incident_id)

    async def update_incident(
        self,
        incident_id: uuid.UUID,
        *,
        status: str | None = None,
        description: str | None = None,
        resolved_at: datetime | None = None,
    ) -> SecurityIncident:
        incident = await self.get_incident(incident_id)
        if incident is None:
            raise IncidentNotFound(str(incident_id))
        if status is not None:
            incident.status = status
        if description is not None:
            incident.description = description
        if resolved_at is not None:
            incident.resolved_at = resolved_at
        await self._db.flush()
        await self._db.refresh(incident)
        return incident
