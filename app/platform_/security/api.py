"""FastAPI router for /platform/security/* (Phase 9).

Gates: CurrentSupport for every read, CurrentAdmin for incident writes.
Incident CRUD is a direct action (no maker-checker) and is audited via
AuditableMixin on SecurityIncident. Dependency scans are read-only here —
the scan_dependencies beat is their only writer.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_platform_session
from app.platform_.auth import CurrentAdmin, CurrentSupport
from app.platform_.security.schemas import (
    DependencyScanOut,
    IncidentStatus,
    SecurityIncidentCreateIn,
    SecurityIncidentOut,
    SecurityIncidentUpdateIn,
)
from app.platform_.security.service import IncidentNotFound, SecurityService

router = APIRouter(prefix="/platform/security", tags=["platform-security"])

PlatformSession = Annotated[AsyncSession, Depends(get_platform_session)]


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Security incident not found."
    )


@router.get("/dependencies", response_model=list[DependencyScanOut])
async def list_dependency_scans(
    session: PlatformSession,
    _user: CurrentSupport,
    ecosystem: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[DependencyScanOut]:
    """Scan history, newest first; the first row is the latest scan."""
    rows = await SecurityService(session).list_scans(ecosystem=ecosystem, limit=limit)
    return [DependencyScanOut.model_validate(r) for r in rows]


@router.get("/incidents", response_model=list[SecurityIncidentOut])
async def list_incidents(
    session: PlatformSession,
    _user: CurrentSupport,
    status_filter: Annotated[IncidentStatus | None, Query(alias="status")] = None,
) -> list[SecurityIncidentOut]:
    rows = await SecurityService(session).list_incidents(status=status_filter)
    return [SecurityIncidentOut.model_validate(r) for r in rows]


@router.get("/incidents/{incident_id}", response_model=SecurityIncidentOut)
async def get_incident(
    incident_id: uuid.UUID, session: PlatformSession, _user: CurrentSupport
) -> SecurityIncidentOut:
    incident = await SecurityService(session).get_incident(incident_id)
    if incident is None:
        raise _not_found()
    return SecurityIncidentOut.model_validate(incident)


@router.post(
    "/incidents",
    response_model=SecurityIncidentOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_incident(
    body: SecurityIncidentCreateIn, session: PlatformSession, user: CurrentAdmin
) -> SecurityIncidentOut:
    incident = await SecurityService(session).create_incident(
        title=body.title,
        severity=body.severity,
        description=body.description,
        detected_at=body.detected_at,
        created_by=user.id,
    )
    return SecurityIncidentOut.model_validate(incident)


@router.patch("/incidents/{incident_id}", response_model=SecurityIncidentOut)
async def update_incident(
    incident_id: uuid.UUID,
    body: SecurityIncidentUpdateIn,
    session: PlatformSession,
    _user: CurrentAdmin,
) -> SecurityIncidentOut:
    try:
        incident = await SecurityService(session).update_incident(
            incident_id,
            status=body.status,
            description=body.description,
            resolved_at=body.resolved_at,
        )
    except IncidentNotFound as exc:
        raise _not_found() from exc
    return SecurityIncidentOut.model_validate(incident)
