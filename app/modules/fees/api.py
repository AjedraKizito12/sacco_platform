from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.core.db import TenantDB
from app.modules.fees.models import FeeType
from app.modules.fees.schemas import (
    FeeAssessmentCreateIn,
    FeeAssessmentDetailOut,
    FeeAssessmentOut,
    FeeChargingConfirmIn,
    FeeChargingPreviewOut,
    FeeCollectionCreateIn,
    FeeCollectionOut,
    FeeTypeCreateIn,
    FeeTypeOut,
    FeeTypePatchIn,
    FeeWaiverIn,
    FeeWaiverRequestOut,
    MemberFeeOut,
)
from app.modules.fees.service import (
    FeeAssessmentService,
    FeeChargingNotAllowed,
    FeeCollectionService,
    ScheduledFeeService,
    resolve_fee_type_code,
)
from app.modules.fees.waivers import CannotWaive, FeeWaiverService, NothingToWaive
from app.modules.iam.dependencies import CurrentMember, Staff, needs
from app.modules.ledger.service import LedgerService
from app.modules.reversals.service import ReversalService

router = APIRouter(prefix="/fees", tags=["fees"])
# Member self-service fees (read-only; scoped to the current member).
member_router = APIRouter(prefix="/member/fees", tags=["member-fees"])
Session = TenantDB


@member_router.get("", response_model=list[MemberFeeOut])
async def member_fees(session: Session, member: CurrentMember) -> list[MemberFeeOut]:
    """List the current member's own fees and the penalties on their loans."""
    # Members see that a fee was waived and how much, not who asked or why.
    hidden = {"waived_by": None, "waiver_reason": None, "waiver_journal_entry_id": None}
    return [
        MemberFeeOut(
            **FeeAssessmentOut.model_validate(fee).model_dump() | hidden,
            fee_name=name, loan_reference=loan_reference, owed=owed,
        )
        for fee, name, loan_reference, owed in await FeeAssessmentService(session).for_member(
            member.id
        )
    ]


# ── Fee Types ─────────────────────────────────────────────────────────────────


@router.get("/types", response_model=list[FeeTypeOut])
async def list_fee_types(
    session: Session,
    user: Annotated[Staff, needs("fees.view")],
    include_inactive: bool = False,
) -> list[FeeTypeOut]:
    q = select(FeeType).order_by(FeeType.name)
    if not include_inactive:
        q = q.where(FeeType.is_active.is_(True))
    result = await session.execute(q)
    return [FeeTypeOut.model_validate(ft) for ft in result.scalars().all()]


@router.get("/types/{fee_type_id}", response_model=FeeTypeOut)
async def get_fee_type(
    fee_type_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("fees.view")]
) -> FeeTypeOut:
    ft = await session.get(FeeType, fee_type_id)
    if ft is None:
        raise HTTPException(status_code=404, detail=f"FeeType '{fee_type_id}' not found")
    return FeeTypeOut.model_validate(ft)


@router.post("/types", response_model=FeeTypeOut, status_code=201)
async def create_fee_type(
    body: FeeTypeCreateIn, session: Session, user: Annotated[Staff, needs("fees.manage_types")]
) -> FeeTypeOut:
    ledger_svc = LedgerService(session)
    try:
        code = await resolve_fee_type_code(session, code=body.code, name=body.name)
        await ledger_svc.require_usable_code(body.gl_income_account_code, "fee_income")
        await ledger_svc.require_usable_code(body.gl_receivable_account_code, "fee_receivable")
    except ValueError as exc:
        status_code = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    ft = FeeType(
        code=code,
        name=body.name,
        description=body.description,
        applicable_to=body.applicable_to,
        amount_kind=body.amount_kind,
        amount=body.amount,
        currency=body.currency,
        trigger_kind=body.trigger_kind,
        event_name=body.event_name,
        schedule_config=body.schedule_config,
        gl_income_account_code=body.gl_income_account_code,
        gl_receivable_account_code=body.gl_receivable_account_code,
        requires_collection=body.requires_collection,
    )
    session.add(ft)
    await session.flush()
    return FeeTypeOut.model_validate(ft)


@router.patch("/types/{fee_type_id}", response_model=FeeTypeOut)
async def patch_fee_type(
    fee_type_id: uuid.UUID,
    body: FeeTypePatchIn,
    session: Session,
    user: Annotated[Staff, needs("fees.manage_types")],
) -> FeeTypeOut:
    ft = await session.get(FeeType, fee_type_id)
    if ft is None:
        raise HTTPException(status_code=404, detail=f"FeeType '{fee_type_id}' not found")
    if body.name is not None:
        ft.name = body.name
    if body.description is not None:
        ft.description = body.description
    if body.amount is not None:
        ft.amount = body.amount
    if body.is_active is not None:
        ft.is_active = body.is_active
        if not body.is_active:
            # Switching it back on must not charge everyone by surprise.
            ft.charging_starts_on = None
    if body.requires_collection is not None:
        ft.requires_collection = body.requires_collection
    await session.flush()
    return FeeTypeOut.model_validate(ft)


@router.get("/types/{fee_type_id}/charging-preview", response_model=FeeChargingPreviewOut)
async def preview_fee_charging(
    fee_type_id: uuid.UUID,
    session: Session,
    user: Annotated[Staff, needs("fees.manage_types")],
    starts_on: date | None = None,
) -> FeeChargingPreviewOut:
    """What the daily job would charge on its first run. Changes nothing."""
    ft = await session.get(FeeType, fee_type_id)
    if ft is None:
        raise HTTPException(status_code=404, detail=f"FeeType '{fee_type_id}' not found")
    try:
        preview = await ScheduledFeeService(session).preview(ft, starts_on=starts_on)
    except FeeChargingNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FeeChargingPreviewOut.model_validate(preview)


@router.post("/types/{fee_type_id}/confirm-charging", response_model=FeeTypeOut)
async def confirm_fee_charging(
    fee_type_id: uuid.UUID,
    body: FeeChargingConfirmIn,
    session: Session,
    user: Annotated[Staff, needs("fees.manage_types")],
) -> FeeTypeOut:
    ft = await session.get(FeeType, fee_type_id, with_for_update=True)
    if ft is None:
        raise HTTPException(status_code=404, detail=f"FeeType '{fee_type_id}' not found")
    try:
        await ScheduledFeeService(session).confirm(ft, starts_on=body.starts_on)
    except FeeChargingNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FeeTypeOut.model_validate(ft)


# ── Fee Assessments ───────────────────────────────────────────────────────────


@router.get("/assessments", response_model=list[FeeAssessmentOut])
async def list_assessments(
    session: Session,
    user: Annotated[Staff, needs("fees.view")],
    status: str | None = Query(default=None),
    member_id: uuid.UUID | None = Query(default=None),
    loan_id: uuid.UUID | None = Query(default=None, description="The penalties of one loan"),
    fee_type_code: str | None = Query(default=None),
) -> list[FeeAssessmentOut]:
    svc = FeeAssessmentService(session)
    assessments = await svc.list_assessments(
        status=status,
        target_type="loan" if loan_id else "member" if member_id else None,
        target_id=loan_id or member_id,
        fee_type_code=fee_type_code,
    )
    return [FeeAssessmentOut.model_validate(a) for a in assessments]


@router.get("/assessments/{assessment_id}", response_model=FeeAssessmentDetailOut)
async def get_assessment(
    assessment_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("fees.view")]
) -> FeeAssessmentDetailOut:
    try:
        svc = FeeAssessmentService(session)
        assessment = await svc.get_assessment(assessment_id)
        collections = await FeeCollectionService(session).list_collections(assessment_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    data = FeeAssessmentOut.model_validate(assessment).model_dump()
    notes = await ReversalService(session).notes("fee_collection", collections, for_staff=True)
    data["collections"] = out = [FeeCollectionOut.model_validate(c) for c in collections]
    for c in out:
        c.reversal = notes.get(c.id)
        c.can_reverse = (
            c.reversal is None
            and assessment.status in ("partially_paid", "paid")
            # Those are taken back with the repayment, on the loan.
            and c.method != "loan_repayment"
        )
    data["owed"] = await FeeCollectionService(session).owed(assessment)
    data["waiver_request_id"] = waiting = await FeeWaiverService(session).waiting_request(assessment_id)
    data["can_waive"] = data["owed"] > 0 and waiting is None
    return FeeAssessmentDetailOut.model_validate(data)


@router.post("/assessments", response_model=FeeAssessmentOut, status_code=201)
async def create_assessment(
    body: FeeAssessmentCreateIn, session: Session, user: Annotated[Staff, needs("fees.charge")]
) -> FeeAssessmentOut:
    ft = await session.get(FeeType, body.fee_type_id)
    if ft is None:
        raise HTTPException(status_code=404, detail=f"FeeType '{body.fee_type_id}' not found")
    try:
        svc = FeeAssessmentService(session)
        assessment = await svc.assess(
            fee_type=ft,
            target_type=body.target_type,
            target_id=body.target_id,
            period_start=body.period_start,
            period_end=body.period_end,
            triggered_by_event_id=None,
            actor=user.id,
            idempotency_key=f"manual-{body.fee_type_id}-{body.target_id}-{body.period_start}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FeeAssessmentOut.model_validate(assessment)


@router.post(
    "/assessments/{assessment_id}/waive", response_model=FeeWaiverRequestOut, status_code=202
)
async def request_waiver(
    assessment_id: uuid.UUID,
    body: FeeWaiverIn,
    session: Session,
    user: Annotated[Staff, needs("fees.waive_request")],
) -> FeeWaiverRequestOut:
    """Ask for what is still owed to be waived. Somebody else approves it under /approvals."""
    try:
        request = await FeeWaiverService(session).request(
            assessment_id=assessment_id,
            reason=body.reason,
            requested_by=user.id,
            idempotency_key=body.idempotency_key,
        )
    except NothingToWaive as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CannotWaive as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return FeeWaiverRequestOut(approval_request_id=request.id, status=request.status)


# ── Fee Collections ───────────────────────────────────────────────────────────


@router.post("/collections", response_model=FeeCollectionOut, status_code=201)
async def create_collection(
    body: FeeCollectionCreateIn, session: Session, user: Annotated[Staff, needs("fees.collect")]
) -> FeeCollectionOut:
    if body.method not in ("cash", "journal_voucher"):
        raise HTTPException(
            status_code=400,
            detail="API collections must use 'cash' or 'journal_voucher'. 'savings_deduction' is automatic only.",
        )
    try:
        svc = FeeCollectionService(session)
        collection = await svc.collect(
            assessment_id=body.fee_assessment_id,
            amount=body.amount,
            method=body.method,
            collected_by=user.id,
            idempotency_key=body.idempotency_key,
            contra_account_id=body.contra_account_id,
        )
    except ValueError as exc:
        status_code = 404 if "not found" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return FeeCollectionOut.model_validate(collection)
