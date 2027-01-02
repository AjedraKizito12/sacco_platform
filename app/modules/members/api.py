from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request

from app.core.config import get_settings
from app.core.db import PlatformDB, TenantDB
from app.core.kyc.schemas import KycCompletionOut, KycRequirementsIn, KycRequirementsOut
from app.modules.iam.dependencies import CurrentMember, Staff, needs
from app.modules.iam.keys.service import KeyService
from app.modules.iam.member_auth.schemas import EnablePortalAccessOut
from app.modules.iam.member_auth.schemas import MemberOut as MemberSelfOut
from app.modules.iam.reset_links import password_email_on
from app.modules.members.details import CannotChange, MemberDetailsService, NoSuchMember
from app.modules.members.kyc import MemberKycRequirementsService, member_kyc_completion
from app.modules.members.kyc_submissions import (
    KycCannotApply,
    KycFieldConflict,
    KycReviewService,
    MemberSelfService,
    SubmissionNotFound,
    SubmissionNotPending,
)
from app.modules.members.schemas import (
    IdentityChangeIn,
    KycRejectIn,
    KycSubmissionDetailOut,
    KycSubmissionIn,
    KycSubmissionListItemOut,
    KycSubmissionOut,
    MemberEditIn,
    MemberEditOut,
    MemberIn,
    MemberKycOut,
    MemberKycValues,
    MemberOut,
    MemberSelfKycOut,
    StatusChangeIn,
    StatusChangeOut,
)
from app.modules.members.service import MemberService

router = APIRouter(prefix="/members", tags=["members"])
# Member self-service routes live under /member/* (distinct from operator /members/*).
member_router = APIRouter(prefix="/member", tags=["member-self"])

Session = TenantDB
PlatformSession = PlatformDB


@member_router.get("/me", response_model=MemberSelfOut)
async def member_self(member: CurrentMember) -> MemberSelfOut:
    """Return the authenticated member's own profile."""
    return MemberSelfOut.model_validate(member)


@member_router.get("/me/kyc", response_model=MemberSelfKycOut)
async def member_self_kyc(member: CurrentMember, session: Session) -> MemberSelfKycOut:
    completion = await member_kyc_completion(session, member)
    latest = await MemberSelfService(session).latest_submission(member.id)
    return MemberSelfKycOut(
        completion=KycCompletionOut.from_completion(completion),
        values=MemberKycValues.model_validate(member),
        latest_submission=KycSubmissionOut.from_row(latest) if latest else None,
    )


@member_router.post("/me/kyc", response_model=KycSubmissionOut, status_code=201)
async def member_submit_kyc(
    body: KycSubmissionIn, member: CurrentMember, session: Session
) -> KycSubmissionOut:
    """Submit/resubmit KYC. Supersedes any open pending submission in place —
    naturally idempotent, so a retried POST converges on the same state."""
    submission = await MemberSelfService(session).submit_kyc(
        member.id, body.model_dump()
    )
    return KycSubmissionOut.from_row(submission)


@router.post("", response_model=MemberOut, status_code=201)
async def register_member(
    body: MemberIn, session: Session, user: Annotated[Staff, needs("members.register")]
) -> MemberOut:
    svc = MemberService(session)
    try:
        member = await svc.register_member(
            full_name=body.full_name,
            date_of_birth=body.date_of_birth,
            gender=body.gender,
            created_by=user.id,
            phone=body.phone,
            email=body.email,
            physical_address=body.physical_address,
            national_id_number=body.national_id_number,
            id_document_type=body.id_document_type,
            id_document_number=body.id_document_number,
            id_issued_date=body.id_issued_date,
            id_expiry_date=body.id_expiry_date,
        )
    except ValueError as exc:
        if "already exists" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MemberOut.model_validate(member)


@router.get("", response_model=list[MemberOut])
async def list_members(
    session: Session, user: Annotated[Staff, needs("members.view")], status: str | None = None
) -> list[MemberOut]:
    svc = MemberService(session)
    members = await svc.list_members(status=status)
    return [MemberOut.model_validate(m) for m in members]


@router.get("/kyc-requirements", response_model=KycRequirementsOut)
async def get_member_kyc_requirements(
    session: Session, _user: Annotated[Staff, needs("members.view", "settings.organization")]
) -> KycRequirementsOut:
    # NOTE: registered before /{member_id} — a UUID-typed path param would
    # otherwise swallow this literal segment and 422.
    config = await MemberKycRequirementsService(session).list_config()
    return KycRequirementsOut.from_config(config)


@router.put("/kyc-requirements", response_model=KycRequirementsOut)
async def put_member_kyc_requirements(
    body: KycRequirementsIn, session: Session, _user: Annotated[Staff, needs("settings.organization")]
) -> KycRequirementsOut:
    svc = MemberKycRequirementsService(session)
    await svc.replace(body.required)
    return KycRequirementsOut.from_config(await svc.list_config())


@router.get("/kyc-submissions", response_model=list[KycSubmissionListItemOut])
async def list_kyc_submissions(
    session: Session,
    _user: Annotated[Staff, needs("members.view")],
    status: Literal["pending", "approved", "rejected"] | None = None,
) -> list[KycSubmissionListItemOut]:
    # NOTE: registered before /{member_id} — same shadowing rule as
    # /kyc-requirements (a UUID path param would swallow this literal and 422).
    rows = await KycReviewService(session).list(status=status)
    return [
        KycSubmissionListItemOut(
            id=s.id,
            member_id=m.id,
            member_number=m.member_number,
            full_name=m.full_name,
            status=s.status,
            submitted_at=s.submitted_at,
        )
        for s, m in rows
    ]


@router.get("/kyc-submissions/{submission_id}", response_model=KycSubmissionDetailOut)
async def get_kyc_submission(
    submission_id: uuid.UUID, session: Session, _user: Annotated[Staff, needs("members.view")]
) -> KycSubmissionDetailOut:
    try:
        submission, member = await KycReviewService(session).get(submission_id)
    except SubmissionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return KycSubmissionDetailOut(
        submission=KycSubmissionOut.from_row(submission),
        member_number=member.member_number,
        full_name=member.full_name,
        current=MemberKycValues.model_validate(member),
    )


@router.post("/kyc-submissions/{submission_id}/approve", response_model=KycSubmissionOut)
async def approve_kyc_submission(
    submission_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("members.review_kyc")]
) -> KycSubmissionOut:
    """Single-reviewer approval (NOT maker-checker, per the 2026-06-29 spec).
    Applies the proposed snapshot to the member row; never touches status."""
    try:
        submission = await KycReviewService(session).approve(
            submission_id, reviewer_id=user.id
        )
    except SubmissionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (SubmissionNotPending, KycFieldConflict, KycCannotApply) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return KycSubmissionOut.from_row(submission)


@router.post("/kyc-submissions/{submission_id}/reject", response_model=KycSubmissionOut)
async def reject_kyc_submission(
    submission_id: uuid.UUID,
    body: KycRejectIn,
    session: Session,
    user: Annotated[Staff, needs("members.review_kyc")],
) -> KycSubmissionOut:
    try:
        submission = await KycReviewService(session).reject(
            submission_id, reviewer_id=user.id, reason=body.reason
        )
    except SubmissionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SubmissionNotPending as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return KycSubmissionOut.from_row(submission)


@router.get("/{member_id}", response_model=MemberOut)
async def get_member(
    member_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("members.view")]
) -> MemberOut:
    svc = MemberService(session)
    try:
        member = await svc.get_member(member_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return MemberOut.model_validate(member)


@router.patch("/{member_id}", response_model=MemberEditOut)
async def edit_member(
    member_id: uuid.UUID,
    body: MemberEditIn,
    session: Session,
    _user: Annotated[Staff, needs("members.edit")],
) -> MemberEditOut:
    """Correct contact details. Sending the same edit again changes nothing more."""
    try:
        member, same_phone = await MemberDetailsService(session).edit(
            member_id, body.values, body.seen
        )
    except NoSuchMember as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CannotChange as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return MemberEditOut(member=MemberOut.model_validate(member), same_phone=same_phone)


@router.post(
    "/{member_id}/identity-changes", response_model=StatusChangeOut, status_code=202
)
async def request_identity_change(
    member_id: uuid.UUID,
    body: IdentityChangeIn,
    session: Session,
    user: Annotated[Staff, needs("members.identity_request")],
) -> StatusChangeOut:
    """Ask for a new name, birth date, ID or email. Someone else must approve it."""
    try:
        request = await MemberDetailsService(session).request_identity_change(
            member_id,
            body.values,
            body.seen,
            reason=body.reason,
            requested_by=user.id,
            idempotency_key=body.idempotency_key,
        )
    except NoSuchMember as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CannotChange as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return StatusChangeOut(approval_request_id=request.id, status=request.status)


@router.get("/{member_id}/kyc", response_model=MemberKycOut)
async def get_member_kyc(
    member_id: uuid.UUID, session: Session, _user: Annotated[Staff, needs("members.view")]
) -> MemberKycOut:
    svc = MemberService(session)
    try:
        member = await svc.get_member(member_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    completion = await member_kyc_completion(session, member)
    return MemberKycOut(
        member_id=member.id, completion=KycCompletionOut.from_completion(completion)
    )


@router.post("/{member_id}/enable-portal-access", response_model=EnablePortalAccessOut)
async def enable_portal_access(
    member_id: uuid.UUID,
    request: Request,
    session: Session,
    user: Annotated[Staff, needs("members.portal_access")],
    platform_db: PlatformSession,
) -> EnablePortalAccessOut:
    """Enable member portal login and mint a one-time set-password token.

    The code is returned once for staff to hand over, and the member is emailed
    their own link as well. Either one is redeemed via
    POST /member/auth/password-reset/confirm and ends the other.
    """
    settings = get_settings()
    tenant_slug = request.headers.get(settings.tenant_header, "")
    redis = getattr(request.app.state, "redis", None)
    svc = MemberService(session)
    # enable_portal_access raises HTTPException (404 unknown / 400 no-email) which
    # FastAPI surfaces directly.
    token, ttl = await svc.enable_portal_access(
        member_id,
        key_service=KeyService(session=platform_db),
        redis=redis,
        tenant_slug=tenant_slug,
    )
    return EnablePortalAccessOut(
        member_id=member_id,
        portal_enabled=True,
        set_password_token=token,
        expires_in=ttl,
        password_email_on=password_email_on("member"),
    )


@router.post("/{member_id}/status-change", response_model=StatusChangeOut, status_code=202)
async def submit_status_change(
    member_id: uuid.UUID,
    body: StatusChangeIn,
    session: Session,
    user: Annotated[Staff, needs("members.status_request")],
) -> StatusChangeOut:
    svc = MemberService(session)
    try:
        approval_id = await svc.submit_status_change(
            member_id=member_id,
            new_status=body.new_status,
            submitted_by=user.id,
            reason=body.reason,
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        if "not found" in str(exc):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StatusChangeOut(approval_request_id=approval_id, status="pending")
