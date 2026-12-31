"""/staff-roles — the roles a SACCO defines, and what can go into them."""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_tenant_session
from app.modules.iam.dependencies import Staff, needs
from app.modules.iam.permissions import ADMIN_PERMISSIONS, AREAS, CATALOGUE
from app.modules.iam.roles.schemas import (
    PermissionAreaOut,
    PermissionOut,
    RoleIn,
    RoleOut,
    RolePatchIn,
)
from app.modules.iam.roles.service import (
    RoleConflict,
    RoleNotFound,
    RoleService,
    RoleView,
    UnknownPermission,
)

router = APIRouter(prefix="/staff-roles", tags=["staff-roles"])

Session = Annotated[AsyncSession, Depends(get_tenant_session)]
# Whoever adds staff needs the names of the roles too.
RoleReader = Annotated[Staff, needs("staff.manage")]
RoleManager = Annotated[Staff, needs("staff.manage_roles")]


def _out(role: RoleView) -> RoleOut:
    return RoleOut.model_validate(role, from_attributes=True)


@router.get("", response_model=list[RoleOut])
async def list_roles(session: Session, _user: RoleReader) -> list[RoleOut]:
    return [_out(role) for role in await RoleService(session).list_roles()]


@router.get("/permissions", response_model=list[PermissionAreaOut])
async def list_permissions(_user: RoleReader) -> list[PermissionAreaOut]:
    return [
        PermissionAreaOut(
            key=area,
            label=label,
            permissions=[
                PermissionOut(
                    key=p.key,
                    label=p.label,
                    kind=p.kind,
                    needs=list(p.needs),
                    admin_only=p.admin_only,
                    held_by_admin=p.key in ADMIN_PERMISSIONS,
                )
                for p in CATALOGUE
                if p.area == area
            ],
        )
        for area, label in AREAS.items()
    ]


@router.post("", response_model=RoleOut, status_code=201)
async def create_role(body: RoleIn, session: Session, actor: RoleManager) -> RoleOut:
    try:
        return _out(
            await RoleService(session).create_role(
                actor=actor,
                name=body.name,
                description=body.description,
                permissions=body.permissions,
            )
        )
    except RoleConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UnknownPermission as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{role_id}", response_model=RoleOut)
async def get_role(role_id: uuid.UUID, session: Session, _user: RoleReader) -> RoleOut:
    try:
        return _out(await RoleService(session).get_role(role_id))
    except RoleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{role_id}", response_model=RoleOut)
async def patch_role(
    role_id: uuid.UUID, body: RolePatchIn, session: Session, actor: RoleManager
) -> RoleOut:
    try:
        return _out(
            await RoleService(session).update_role(
                actor=actor, role_id=role_id, changes=body.model_dump(exclude_unset=True)
            )
        )
    except RoleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RoleConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UnknownPermission as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/{role_id}", status_code=204)
async def delete_role(role_id: uuid.UUID, session: Session, actor: RoleManager) -> Response:
    try:
        await RoleService(session).delete_role(actor=actor, role_id=role_id)
    except RoleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RoleConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(status_code=204)
