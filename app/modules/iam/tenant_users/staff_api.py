"""/staff — the SACCO admin manages the SACCO's own staff accounts."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_tenant_session
from app.modules.iam.dependencies import CurrentTenantAdmin
from app.modules.iam.reset_links import password_email_on
from app.modules.iam.tenant_users.schemas import (
    PasswordResetOut,
    StaffUserCreateIn,
    StaffUserCreateOut,
    StaffUserOut,
    StaffUserPatchIn,
)
from app.modules.iam.tenant_users.staff_service import (
    LastAdminError,
    StaffConflict,
    StaffInactive,
    StaffNotFound,
    StaffService,
)

router = APIRouter(prefix="/staff", tags=["staff"])

Session = Annotated[AsyncSession, Depends(get_tenant_session)]


@router.get("", response_model=list[StaffUserOut])
async def list_staff(session: Session, _admin: CurrentTenantAdmin) -> list[StaffUserOut]:
    return [StaffUserOut.model_validate(u) for u in await StaffService(session).list_users()]


@router.post("", response_model=StaffUserCreateOut, status_code=201)
async def create_staff(
    body: StaffUserCreateIn, request: Request, session: Session, _admin: CurrentTenantAdmin
) -> StaffUserCreateOut:
    svc = StaffService(session, redis=getattr(request.app.state, "redis", None))
    try:
        user = await svc.create_user(
            email=str(body.email), full_name=body.full_name, is_admin=body.is_admin
        )
    except StaffConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return StaffUserCreateOut(
        user=StaffUserOut.model_validate(user),
        password_email_on=password_email_on(),
    )


@router.get("/{user_id}", response_model=StaffUserOut)
async def get_staff(
    user_id: uuid.UUID, session: Session, _admin: CurrentTenantAdmin
) -> StaffUserOut:
    try:
        user = await StaffService(session).get_user(user_id)
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StaffUserOut.model_validate(user)


@router.patch("/{user_id}", response_model=StaffUserOut)
async def patch_staff(
    user_id: uuid.UUID,
    body: StaffUserPatchIn,
    request: Request,
    session: Session,
    _admin: CurrentTenantAdmin,
) -> StaffUserOut:
    svc = StaffService(session, redis=getattr(request.app.state, "redis", None))
    try:
        user = await svc.update_user(
            user_id=user_id,
            full_name=body.full_name,
            is_active=body.is_active,
            is_admin=body.is_admin,
        )
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LastAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return StaffUserOut.model_validate(user)


@router.post("/{user_id}/password-reset", response_model=PasswordResetOut)
async def reset_staff_password(
    user_id: uuid.UUID, request: Request, session: Session, _admin: CurrentTenantAdmin
) -> PasswordResetOut:
    svc = StaffService(session, redis=getattr(request.app.state, "redis", None))
    try:
        user = await svc.email_password_link(user_id=user_id)
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaffInactive as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return PasswordResetOut(
        user_id=user.id,
        password_email_on=password_email_on(),
    )
