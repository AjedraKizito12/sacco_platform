from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_tenant_session
from app.modules.iam.dependencies import (
    CurrentPermissions,
    CurrentTenantUser,
    Staff,
    needs,
)
from app.modules.iam.permissions import APPROVALS, PermissionDenied
from app.modules.maker_checker.models.tenant import ApprovalSettings, TenantApprovalRequest
from app.modules.maker_checker.registry import operation_type_permissions, request_permissions
from app.modules.maker_checker.schemas import (
    ApprovalActionOut,
    ApprovalActionRequest,
    ApprovalRequestDetailOut,
    ApprovalRequestOut,
    ApprovalSettingsIn,
    ApprovalSettingsOut,
    RejectRequest,
    SubmitApprovalRequest,
)
from app.modules.maker_checker.service import ApprovalService

router = APIRouter(prefix="/approvals", tags=["maker-checker"])

Session = Annotated[AsyncSession, Depends(get_tenant_session)]


@router.post("", response_model=ApprovalRequestOut, status_code=201)
async def submit_approval(
    body: SubmitApprovalRequest,
    session: Session,
    user: Annotated[Staff, needs("settings.raise_request")],
    held: CurrentPermissions,
) -> ApprovalRequestOut:
    """Raise any kind of request by hand. Admin only, and only a kind the admin
    could also request through its own form."""
    needed = request_permissions.get(body.operation_type)
    if needed is not None and needed not in held:
        raise PermissionDenied.missing(needed)
    svc = ApprovalService(session)
    try:
        request = await svc.submit(
            operation_type=body.operation_type,
            payload=body.payload,
            requested_by=user.id,
            required_approvals=body.required_approvals,
            expires_at=body.expires_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return ApprovalRequestOut.model_validate(request)


def _visible_operations(held: frozenset[str]) -> set[str]:
    """The kinds of request someone may make or decide."""
    return {
        operation
        for operation, approve in operation_type_permissions.items()
        if approve in held or request_permissions.get(operation) in held
    }


def _can_decide(
    row: TenantApprovalRequest,
    user_id: uuid.UUID,
    held: frozenset[str],
    decided: set[uuid.UUID],
) -> bool:
    return (
        row.status == "pending"
        and row.requested_by != user_id
        and row.id not in decided
        and operation_type_permissions.get(row.operation_type) in held
    )


@router.get("/settings", response_model=ApprovalSettingsOut)
async def get_approval_settings(
    session: Session, _user: CurrentTenantUser
) -> ApprovalSettingsOut:
    row = await session.scalar(select(ApprovalSettings))
    return ApprovalSettingsOut(two_approver_amount=row.two_approver_amount if row else None)


@router.put("/settings", response_model=ApprovalSettingsOut)
async def put_approval_settings(
    body: ApprovalSettingsIn,
    session: Session,
    _user: Annotated[Staff, needs("settings.approval_rules")],
) -> ApprovalSettingsOut:
    """Requests already waiting keep the number of approvers they were made with."""
    row = await session.scalar(select(ApprovalSettings).with_for_update())
    if row is None:
        session.add(ApprovalSettings(two_approver_amount=body.two_approver_amount))
    else:
        row.two_approver_amount = body.two_approver_amount
    await session.commit()
    return ApprovalSettingsOut(two_approver_amount=body.two_approver_amount)


@router.get("", response_model=list[ApprovalRequestOut])
async def list_approvals(
    session: Session,
    user: CurrentTenantUser,
    held: CurrentPermissions,
    status: str | None = Query(None),
    operation_type: str | None = Query(None),
    requested_by: uuid.UUID | None = Query(None),
) -> list[ApprovalRequestOut]:
    """Requests the person may make or decide, and everything they asked for."""
    q = (
        select(TenantApprovalRequest)
        .where(
            TenantApprovalRequest.operation_type.in_(_visible_operations(held))
            | (TenantApprovalRequest.requested_by == user.id)
        )
        .order_by(TenantApprovalRequest.requested_at.desc())
    )
    if status:
        q = q.where(TenantApprovalRequest.status == status)
    if operation_type:
        q = q.where(TenantApprovalRequest.operation_type == operation_type)
    if requested_by is not None:
        q = q.where(TenantApprovalRequest.requested_by == requested_by)
    rows = (await session.execute(q)).scalars().all()
    svc = ApprovalService(session)
    decided = await svc.decided_by(user.id)
    out: list[ApprovalRequestOut] = []
    for r in rows:
        dto = ApprovalRequestOut.model_validate(r)
        dto.current_approvals = await svc.approval_count(r.id)
        dto.can_decide = _can_decide(r, user.id, held, decided)
        out.append(dto)
    return out


@router.get("/{request_id}", response_model=ApprovalRequestDetailOut)
async def get_approval(
    request_id: uuid.UUID,
    session: Session,
    user: CurrentTenantUser,
    held: CurrentPermissions,
) -> ApprovalRequestDetailOut:
    row = (
        await session.execute(
            select(TenantApprovalRequest).where(TenantApprovalRequest.id == request_id)
        )
    ).scalar_one_or_none()
    if row is None or (
        row.requested_by != user.id and row.operation_type not in _visible_operations(held)
    ):
        raise HTTPException(status_code=404, detail="Not found")
    svc = ApprovalService(session)
    dto = ApprovalRequestDetailOut.model_validate(row)
    dto.current_approvals = await svc.approval_count(row.id)
    dto.can_decide = _can_decide(row, user.id, held, await svc.decided_by(user.id))
    dto.actions = [ApprovalActionOut.model_validate(a) for a in await svc.list_actions(row.id)]
    return dto


@router.post("/{request_id}/approve", response_model=ApprovalRequestOut)
async def approve(
    request_id: uuid.UUID,
    body: ApprovalActionRequest,
    session: Session,
    # ApprovalService then checks the permission for this kind of request.
    user: Annotated[Staff, needs(*sorted(APPROVALS))],
) -> ApprovalRequestOut:
    svc = ApprovalService(session)
    try:
        request = await svc.approve(
            request_id=request_id, actor_user_id=user.id, comment=body.comment
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return ApprovalRequestOut.model_validate(request)


@router.post("/{request_id}/reject", response_model=ApprovalRequestOut)
async def reject(
    request_id: uuid.UUID,
    body: RejectRequest,
    session: Session,
    # ApprovalService then checks the permission for this kind of request.
    user: Annotated[Staff, needs(*sorted(APPROVALS))],
) -> ApprovalRequestOut:
    svc = ApprovalService(session)
    try:
        request = await svc.reject(
            request_id=request_id, actor_user_id=user.id, reason=body.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return ApprovalRequestOut.model_validate(request)


@router.post("/{request_id}/cancel", response_model=ApprovalRequestOut)
async def cancel(
    request_id: uuid.UUID,
    body: ApprovalActionRequest,
    session: Session,
    user: CurrentTenantUser,
) -> ApprovalRequestOut:
    svc = ApprovalService(session)
    try:
        request = await svc.cancel(request_id=request_id, requested_by=user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.commit()
    return ApprovalRequestOut.model_validate(request)
