"""FastAPI router for /platform/tenants/{tenant_id}/users.

The platform may set up a SACCO's admin and restore admin access, nothing
more: these routes only ever see or change the SACCO's ADMIN accounts.
Ordinary staff belong to the SACCO, which manages them through /staff.
Every change is announced to the SACCO's other admins.

Role gate: CurrentAdmin (admin or above). Operates on the tenant schema via
get_session_for_tenant_schema; not subscription-gated.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session_for_tenant_schema
from app.modules.iam.reset_links import password_email_on
from app.modules.iam.tenant_users.schemas import (
    AdminUserCreateIn,
    AdminUserPatchIn,
    PasswordResetOut,
    StaffUserCreateOut,
    StaffUserOut,
)
from app.modules.iam.tenant_users.staff_service import (
    LastAdminError,
    StaffConflict,
    StaffInactive,
    StaffNotFound,
    StaffService,
)
from app.platform_.auth import CurrentAdmin

router = APIRouter(
    prefix="/platform/tenants/{tenant_id}/users",
    tags=["platform-tenant-users"],
)

# Path-injected cross-schema session.
TenantSchemaSession = Annotated[AsyncSession, Depends(get_session_for_tenant_schema)]


def get_admin_accounts(request: Request, session: TenantSchemaSession) -> StaffService:
    redis = getattr(request.app.state, "redis", None)
    return StaffService(session, redis=redis, admins_only=True)


AdminAccounts = Annotated[StaffService, Depends(get_admin_accounts)]


@router.get("", response_model=list[StaffUserOut])
async def list_tenant_admins(svc: AdminAccounts, _user: CurrentAdmin) -> list[StaffUserOut]:
    return [StaffUserOut.model_validate(u) for u in await svc.list_users()]


@router.post("", response_model=StaffUserCreateOut, status_code=status.HTTP_201_CREATED)
async def create_tenant_admin(
    body: AdminUserCreateIn, svc: AdminAccounts, _user: CurrentAdmin
) -> StaffUserCreateOut:
    try:
        user = await svc.create_user(
            email=str(body.email), full_name=body.full_name, is_admin=True
        )
    except StaffConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await svc.tell_other_admins(user, change="added")
    return StaffUserCreateOut(
        user=StaffUserOut.model_validate(user),
        password_email_on=password_email_on(),
    )


@router.get("/{user_id}", response_model=StaffUserOut)
async def get_tenant_admin(
    user_id: uuid.UUID, svc: AdminAccounts, _user: CurrentAdmin
) -> StaffUserOut:
    try:
        return StaffUserOut.model_validate(await svc.get_user(user_id))
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{user_id}", response_model=StaffUserOut)
async def patch_tenant_admin(
    user_id: uuid.UUID, body: AdminUserPatchIn, svc: AdminAccounts, _user: CurrentAdmin
) -> StaffUserOut:
    try:
        user = await svc.update_user(
            user_id=user_id, full_name=body.full_name, is_active=body.is_active
        )
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LastAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await svc.tell_other_admins(user, change="changed")
    return StaffUserOut.model_validate(user)


@router.post("/{user_id}/password-reset", response_model=PasswordResetOut)
async def reset_tenant_admin_password(
    user_id: uuid.UUID, svc: AdminAccounts, _user: CurrentAdmin
) -> PasswordResetOut:
    try:
        user = await svc.email_password_link(user_id=user_id)
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except StaffInactive as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await svc.tell_other_admins(user, change="emailed a new password link to")
    return PasswordResetOut(
        user_id=user.id,
        password_email_on=password_email_on(),
    )
