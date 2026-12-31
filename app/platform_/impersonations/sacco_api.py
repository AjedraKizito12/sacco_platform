"""/support-access: the SACCO admin decides who from the platform may look in."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_tenant_session
from app.modules.iam.dependencies import Staff, needs
from app.platform_.impersonations.exceptions import (
    SupportRequestClosed,
    SupportRequestNotFound,
)
from app.platform_.impersonations.sacco_service import SaccoSupportAccessService
from app.platform_.impersonations.schemas import (
    SaccoSupportAccessOut,
    SaccoSupportRequestOut,
    SaccoSupportSessionOut,
    SupportAccessRequestOut,
)
from app.platform_.models import Tenant

router = APIRouter(prefix="/support-access", tags=["support-access"])


async def get_support_access(
    request: Request, session: Annotated[AsyncSession, Depends(get_tenant_session)]
) -> SaccoSupportAccessService:
    # get_tenant_session has already validated the slug.
    slug = request.headers.get(get_settings().tenant_header, "")
    tenant_id = await session.scalar(select(Tenant.id).where(Tenant.slug == slug))
    if tenant_id is None:
        raise HTTPException(status_code=404, detail="SACCO not found")
    return SaccoSupportAccessService(session, tenant_id)


SupportAccess = Annotated[SaccoSupportAccessService, Depends(get_support_access)]


@router.get("", response_model=SaccoSupportAccessOut)
async def support_access_overview(
    _admin: Annotated[Staff, needs("settings.support_access")], svc: SupportAccess
) -> SaccoSupportAccessOut:
    return SaccoSupportAccessOut(
        access_minutes=get_settings().impersonation_max_minutes,
        requests=[
            SaccoSupportRequestOut(
                id=r.id,
                requested_by_name=u.full_name,
                requested_by_email=u.email,
                reason=r.reason,
                requested_at=r.requested_at,
                expires_at=r.expires_at,
            )
            for r, u in await svc.open_requests()
        ],
        sessions=[
            SaccoSupportSessionOut(
                id=s.id,
                visitor_name=u.full_name,
                visitor_email=u.email,
                reason=s.reason,
                started_at=s.started_at,
                expires_at=s.expires_at,
            )
            for s, u in await svc.live_sessions()
        ],
    )


@router.post("/requests/{request_id}/approve", response_model=SupportAccessRequestOut)
async def approve_support_access(
    request_id: uuid.UUID,
    admin: Annotated[Staff, needs("settings.support_access")],
    svc: SupportAccess,
) -> SupportAccessRequestOut:
    try:
        return SupportAccessRequestOut.model_validate(await svc.approve(request_id, admin))
    except SupportRequestNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SupportRequestClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/requests/{request_id}/reject", response_model=SupportAccessRequestOut)
async def reject_support_access(
    request_id: uuid.UUID,
    admin: Annotated[Staff, needs("settings.support_access")],
    svc: SupportAccess,
) -> SupportAccessRequestOut:
    try:
        return SupportAccessRequestOut.model_validate(await svc.reject(request_id, admin))
    except SupportRequestNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SupportRequestClosed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/sessions/{impersonation_id}/end", status_code=204)
async def end_support_access(
    impersonation_id: uuid.UUID,
    admin: Annotated[Staff, needs("settings.support_access")],
    svc: SupportAccess,
) -> Response:
    try:
        await svc.end(impersonation_id, admin)
    except SupportRequestNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(status_code=204)
