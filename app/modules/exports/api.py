"""HTTP surface for member data exports.

Two routers: operator `router` at `/exports` (gated by CurrentTenantUser — the
house standard; there is no finer-grained tenant permission dep) and member
`member_router` at `/member/exports` (Task 8, gated by CurrentMember, always
scoped to the current member).

Export create returns 202 + a status_url — generation is asynchronous (the
Celery beat runs process_one). Download streams the stored bytes and writes an
explicit audit row (create + download are the two audited sensitive ops).
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import TenantAuditService
from app.core.db import get_tenant_session
from app.modules.exports.models import MemberExport
from app.modules.exports.schemas import ExportRequestIn, MemberExportOut
from app.modules.exports.service import ExportNotFound, ExportStateError, MemberExportService
from app.modules.iam.dependencies import CurrentMember, Staff, needs

router = APIRouter(prefix="/exports", tags=["exports"])
member_router = APIRouter(prefix="/member/exports", tags=["member-exports"])

Session = Annotated[AsyncSession, Depends(get_tenant_session)]

_MIME = {
    "pdf": "application/pdf",
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _accepted(exp: MemberExport) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={
            "id": str(exp.id),
            "status": exp.status,
            "status_url": f"/exports/{exp.id}",
        },
    )


async def _download(
    session: AsyncSession,
    export_id: uuid.UUID,
    *,
    actor_type: str,
    actor_id: uuid.UUID,
    member_scope: uuid.UUID | None = None,
) -> Response:
    exp = await MemberExportService(session).get(export_id)
    # member_scope enforces per-member isolation: a foreign/absent id is 404,
    # never 403 (no row-existence leak).
    if exp is None or (member_scope is not None and exp.member_id != member_scope):
        raise HTTPException(status_code=404, detail="not found")
    if exp.status != "ready" or exp.file_bytes is None:
        raise HTTPException(status_code=409, detail=f"export not ready ({exp.status})")
    await TenantAuditService(session).record(
        table_name="member_exports",
        record_id=exp.id,
        operation="download",
        actor_type=actor_type,
        actor_id=actor_id,
    )
    await session.commit()
    return Response(
        content=exp.file_bytes,
        media_type=_MIME[exp.format],
        headers={"Content-Disposition": f'attachment; filename="{exp.file_name}"'},
    )


@router.post("/members/{member_id}", response_model=None)
async def operator_request(
    member_id: uuid.UUID,
    payload: ExportRequestIn,
    session: Session,
    user: Annotated[Staff, needs("reports.export_member")],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> JSONResponse:
    exp = await MemberExportService(session).request(
        member_id=member_id,
        requested_by_type="tenant_user",
        requested_by_id=user.id,
        export_type=payload.export_type,
        format=payload.format,
        from_date=payload.from_date,
        to_date=payload.to_date,
        idempotency_key=idempotency_key,
    )
    return _accepted(exp)


@router.get("", response_model=list[MemberExportOut])
async def operator_list(
    session: Session,
    user: Annotated[Staff, needs("reports.export_member")],
    member_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
) -> list[MemberExportOut]:
    q = select(MemberExport).order_by(MemberExport.created_at.desc())
    if member_id is not None:
        q = q.where(MemberExport.member_id == member_id)
    if status is not None:
        q = q.where(MemberExport.status == status)
    rows = (await session.execute(q)).scalars().all()
    return [MemberExportOut.model_validate(r) for r in rows]


@router.get("/{export_id}", response_model=MemberExportOut)
async def operator_get(
    export_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("reports.export_member")]
) -> MemberExportOut:
    exp = await MemberExportService(session).get(export_id)
    if exp is None:
        raise HTTPException(status_code=404, detail="not found")
    return MemberExportOut.model_validate(exp)


@router.get("/{export_id}/download", response_model=None)
async def operator_download(
    export_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("reports.export_member")]
) -> Response:
    return await _download(
        session, export_id, actor_type="tenant_user", actor_id=user.id
    )


@router.delete("/{export_id}", status_code=204)
async def operator_cancel(
    export_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("reports.export_member")]
) -> Response:
    try:
        await MemberExportService(session).cancel(export_id)
    except ExportNotFound as exc:
        raise HTTPException(status_code=404, detail="not found") from exc
    except ExportStateError as exc:
        raise HTTPException(status_code=409, detail="export is not cancellable") from exc
    return Response(status_code=204)


# ── Member self-service: always scoped to the current member; cross-member → 404 ──


@member_router.post("", response_model=None)
async def member_request(
    payload: ExportRequestIn,
    session: Session,
    member: CurrentMember,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> JSONResponse:
    exp = await MemberExportService(session).request(
        member_id=member.id,
        requested_by_type="member",
        requested_by_id=member.id,
        export_type=payload.export_type,
        format=payload.format,
        from_date=payload.from_date,
        to_date=payload.to_date,
        idempotency_key=idempotency_key,
    )
    return _accepted(exp)


@member_router.get("", response_model=list[MemberExportOut])
async def member_list(
    session: Session, member: CurrentMember
) -> list[MemberExportOut]:
    rows = (
        await session.execute(
            select(MemberExport)
            .where(MemberExport.member_id == member.id)
            .order_by(MemberExport.created_at.desc())
        )
    ).scalars().all()
    return [MemberExportOut.model_validate(r) for r in rows]


@member_router.get("/{export_id}", response_model=MemberExportOut)
async def member_get(
    export_id: uuid.UUID, session: Session, member: CurrentMember
) -> MemberExportOut:
    exp = await MemberExportService(session).get(export_id)
    if exp is None or exp.member_id != member.id:
        raise HTTPException(status_code=404, detail="not found")
    return MemberExportOut.model_validate(exp)


@member_router.get("/{export_id}/download", response_model=None)
async def member_download(
    export_id: uuid.UUID, session: Session, member: CurrentMember
) -> Response:
    return await _download(
        session,
        export_id,
        actor_type="member",
        actor_id=member.id,
        member_scope=member.id,
    )


@member_router.delete("/{export_id}", status_code=204)
async def member_cancel(
    export_id: uuid.UUID, session: Session, member: CurrentMember
) -> Response:
    exp = await MemberExportService(session).get(export_id)
    if exp is None or exp.member_id != member.id:
        raise HTTPException(status_code=404, detail="not found")
    try:
        await MemberExportService(session).cancel(export_id)
    except ExportStateError as exc:
        raise HTTPException(status_code=409, detail="export is not cancellable") from exc
    return Response(status_code=204)
