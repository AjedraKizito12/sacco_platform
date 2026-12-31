"""/staff — a SACCO manages its own staff accounts and the roles they hold."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_tenant_session
from app.modules.iam.dependencies import Staff, needs
from app.modules.iam.permissions import PermissionDenied
from app.modules.iam.reset_links import password_email_on
from app.modules.iam.roles.schemas import RoleRef, UserRolesIn
from app.modules.iam.roles.service import RoleNotFound, RoleService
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
StaffManager = Annotated[Staff, needs("staff.manage")]
RoleManager = Annotated[Staff, needs("staff.manage_roles")]


async def _out(session: AsyncSession, *users: Staff) -> list[StaffUserOut]:
    roles = await RoleService(session).roles_by_user(u.id for u in users)
    return [
        StaffUserOut.model_validate(u).model_copy(
            update={"roles": [RoleRef.model_validate(r) for r in roles.get(u.id, [])]}
        )
        for u in users
    ]


async def _target(
    session: AsyncSession, request: Request, actor: Staff, user_id: uuid.UUID
) -> tuple[StaffService, Staff]:
    """The account to change. Only an admin may touch an admin's."""
    svc = StaffService(session, redis=getattr(request.app.state, "redis", None))
    try:
        user = await svc.get_user(user_id)
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if user.is_admin and not actor.is_admin:
        raise PermissionDenied("Only an admin can change another admin's account.")
    return svc, user


@router.get("", response_model=list[StaffUserOut])
async def list_staff(session: Session, _user: StaffManager) -> list[StaffUserOut]:
    return await _out(session, *await StaffService(session).list_users())


@router.post("", response_model=StaffUserCreateOut, status_code=201)
async def create_staff(
    body: StaffUserCreateIn, request: Request, session: Session, actor: StaffManager
) -> StaffUserCreateOut:
    if body.is_admin and not actor.is_admin:
        raise PermissionDenied("Only an admin can make someone an admin.")
    svc = StaffService(session, redis=getattr(request.app.state, "redis", None))
    try:
        user = await svc.create_user(
            email=str(body.email), full_name=body.full_name, is_admin=body.is_admin
        )
        if body.role_ids:
            await RoleService(session).give_first_roles(
                actor=actor, user=user, role_ids=body.role_ids
            )
    except StaffConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RoleNotFound as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StaffUserCreateOut(
        user=(await _out(session, user))[0], password_email_on=password_email_on()
    )


@router.get("/{user_id}", response_model=StaffUserOut)
async def get_staff(user_id: uuid.UUID, session: Session, _user: StaffManager) -> StaffUserOut:
    try:
        user = await StaffService(session).get_user(user_id)
    except StaffNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return (await _out(session, user))[0]


@router.patch("/{user_id}", response_model=StaffUserOut)
async def patch_staff(
    user_id: uuid.UUID,
    body: StaffUserPatchIn,
    request: Request,
    session: Session,
    actor: StaffManager,
) -> StaffUserOut:
    svc, user = await _target(session, request, actor, user_id)
    if body.is_admin is not None and body.is_admin != user.is_admin and not actor.is_admin:
        raise PermissionDenied("Only an admin can make someone an admin.")
    try:
        user = await svc.update_user(
            user_id=user_id,
            full_name=body.full_name,
            is_active=body.is_active,
            is_admin=body.is_admin,
            actor_id=actor.id,
        )
    except LastAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return (await _out(session, user))[0]


@router.put("/{user_id}/roles", response_model=StaffUserOut)
async def put_staff_roles(
    user_id: uuid.UUID,
    body: UserRolesIn,
    request: Request,
    session: Session,
    actor: RoleManager,
) -> StaffUserOut:
    """Replace the person's whole set of roles. Counts from their next click."""
    _svc, user = await _target(session, request, actor, user_id)
    try:
        await RoleService(session).set_user_roles(actor=actor, user=user, role_ids=body.role_ids)
    except RoleNotFound as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return (await _out(session, user))[0]


@router.post("/{user_id}/password-reset", response_model=PasswordResetOut)
async def reset_staff_password(
    user_id: uuid.UUID, request: Request, session: Session, actor: StaffManager
) -> PasswordResetOut:
    svc, user = await _target(session, request, actor, user_id)
    try:
        await svc.email_password_link(user_id=user.id)
    except StaffInactive as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return PasswordResetOut(user_id=user.id, password_email_on=password_email_on())
