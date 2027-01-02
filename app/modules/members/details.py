"""MemberDetailsService: correcting what is on record about a member.

Contact details are saved at once. Anything that says who the member is (name, birth
date, ID) and the email they sign in with is asked for by one person and approved by
another (``members.change_identity``, app/modules/members/executors.py).

Every change names the value the person saw. If that is no longer what is on record,
somebody else got there first and nothing is saved.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

import structlog
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.audit.service import TenantAuditService
from app.core.idempotency import ensure_same_request
from app.modules.maker_checker.models.tenant import TenantApprovalRequest
from app.modules.maker_checker.registry import ExecutionBlocked
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.kyc_submissions import EDITABLE_KYC_FIELDS
from app.modules.members.models import KycSubmission, Member
from app.modules.members.schemas import IdentityValues

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlalchemy.ext.asyncio import AsyncSession

_log = structlog.get_logger(__name__)

IDENTITY_OPERATION = "members.change_identity"

_LABELS = {
    "full_name": "name",
    "date_of_birth": "date of birth",
    "gender": "gender",
    "phone": "phone",
    "email": "email",
    "physical_address": "address",
    "national_id_number": "national ID number",
    "id_document_type": "ID document type",
    "id_document_number": "ID document number",
    "id_issued_date": "ID issue date",
    "id_expiry_date": "ID expiry date",
    "next_of_kin_name": "next of kin's name",
    "next_of_kin_phone": "next of kin's phone",
    "occupation": "occupation",
}

# {field: (on record, new)}
Changes = dict[str, tuple[Any, Any]]


class CannotChange(ExecutionBlocked):
    """The details can't be changed as things stand. The message is for staff.

    Raised before anything is saved, so a waiting request stays pending.
    """


class NoSuchMember(CannotChange):
    """No such member (HTTP 404)."""

    def __init__(self) -> None:
        super().__init__("Member not found")


def _plain(value: Any) -> str | None:
    """A value as the portal sends and shows it. Blank and missing are the same."""
    return (value.isoformat() if isinstance(value, date) else value) or None


def _names(fields: list[str]) -> str:
    return " and ".join(_LABELS[f] for f in fields)


class MemberDetailsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Contact details: saved at once ────────────────────────────────────────

    async def edit(
        self, member_id: uuid.UUID, values: BaseModel, seen: Mapping[str, str | None]
    ) -> tuple[Member, list[str]]:
        """Save contact details. Returns the member, and the member numbers of others
        with the same phone: families share one, so it is a note, not a refusal.

        Repeating the same edit finds nothing left to change and succeeds.
        """
        member = await self._lock(member_id)
        changes = self._changes(
            member, values, seen, "since you opened the form. Reload the page and try again."
        )
        await self._apply(member, changes)
        shared = await self._same_phone(member) if "phone" in changes else []
        return member, shared

    async def _same_phone(self, member: Member) -> list[str]:
        digits = "".join(c for c in member.phone or "" if c.isdigit())
        if len(digits) < 7:
            return []
        # The last nine digits are the same with or without the country code.
        return list(
            await self._session.scalars(
                select(Member.member_number)
                .where(
                    func.right(func.regexp_replace(Member.phone, r"\D", "", "g"), 9)
                    == digits[-9:],
                    Member.id != member.id,
                )
                .order_by(Member.member_number)
                .limit(5)
            )
        )

    # ── Identity and sign-in email: asked for, then approved ──────────────────

    async def request_identity_change(
        self,
        member_id: uuid.UUID,
        values: IdentityValues,
        seen: Mapping[str, str | None],
        *,
        reason: str,
        requested_by: uuid.UUID,
        idempotency_key: str,
    ) -> TenantApprovalRequest:
        """Ask for the change. Nothing changes until somebody else approves it."""
        made = await self._session.scalar(
            select(TenantApprovalRequest).where(
                TenantApprovalRequest.operation_type == IDENTITY_OPERATION,
                TenantApprovalRequest.payload["idempotency_key"].astext == idempotency_key,
            )
        )
        if made is not None:
            asked = {f: _plain(getattr(values, f)) for f in values.model_fields_set}
            recorded = {c["field"]: c["after"] for c in made.payload["changes"]}
            ensure_same_request(
                (made.payload["member_id"], str(member_id)),
                # Fields sent unchanged were left out of the request.
                (recorded, {f: v for f, v in asked.items()
                            if f in recorded or v != (seen.get(f) or None)}),
                (made.payload["reason"], reason),
                (made.requested_by, requested_by),
            )
            return made

        member = await self._lock(member_id)
        changes = self._changes(
            member, values, seen, "since you opened the form. Reload the page and try again."
        )
        if not changes:
            raise CannotChange("These are already the details on record, so nothing would change.")
        await self._check(member, changes)

        approvals = ApprovalService(self._session)
        key = {"member_id": str(member_id)}
        waiting = await approvals.find_pending(IDENTITY_OPERATION, key)
        if waiting is not None:
            if waiting.payload["idempotency_key"] == idempotency_key:
                # The same request sent twice at once; the other one got here first.
                return await self._session.get_one(TenantApprovalRequest, waiting.id)
            raise CannotChange(
                "A change to this member's identity details is already waiting for approval."
            )
        listed = [
            {"field": f, "before": _plain(old), "after": _plain(new)}
            for f, (old, new) in changes.items()
        ]
        request = await approvals.submit(
            operation_type=IDENTITY_OPERATION,
            payload={
                **key,
                "member_number": member.member_number,
                "member": member.full_name,
                "changes": listed,
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
            requested_by=requested_by,
        )
        await self._audit(
            member_id, "identity_change_requested", listed,
            reason=reason, approval_request_id=str(request.id),
        )
        return await self._session.get_one(TenantApprovalRequest, request.id)

    async def execute(self, approval_request_id: uuid.UUID) -> list[str]:
        """Carry out an approved change. Called only by the executor.

        Returns the fields that changed.
        """
        request = await self._session.get_one(TenantApprovalRequest, approval_request_id)
        listed = request.payload["changes"]
        try:
            values = IdentityValues.model_validate({c["field"]: c["after"] for c in listed})
        except ValidationError:
            # Only a hand-made request gets here. The error itself would repeat the values.
            raise CannotChange("The details on this request are not valid. Reject it.") from None

        # Two members can't be given the same ID at the same moment. Taken before the
        # member's row, always in that order.
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('member-identity:' || current_schema()))")
        )
        member = await self._lock(uuid.UUID(request.payload["member_id"]))
        changes = self._changes(
            member, values, {c["field"]: c["before"] for c in listed},
            "since this was asked for. Reject it and ask again.",
        )
        await self._check(member, changes)
        await self._apply(member, changes)
        await self._audit(
            member.id, "identity_change", listed,
            reason=request.payload["reason"], requested_by=str(request.requested_by),
            approval_request_id=str(approval_request_id),
        )
        return sorted(changes)

    async def _check(self, member: Member, changes: Changes) -> None:
        """Refuse what would clash with another member or make no sense."""

        def will_be(field: str) -> Any:
            return changes[field][1] if field in changes else getattr(member, field)

        issued, expires = will_be("id_issued_date"), will_be("id_expiry_date")
        dated = changes.keys() & {"id_issued_date", "id_expiry_date"}
        if dated and issued and expires and expires < issued:
            raise CannotChange("The ID can't expire before it was issued.")
        if "email" in changes and will_be("email") is None and member.portal_enabled:
            raise CannotChange(
                "This member signs in to the member portal with this email, so it can be "
                "replaced but not removed."
            )

        for field in ("email", "national_id_number"):
            if field in changes and (value := will_be(field)) is not None:
                await self._refuse_taken(
                    member, _LABELS[field],
                    func.lower(getattr(Member, field)) == value.lower(),
                )
        number = will_be("id_document_number")
        if changes.keys() & {"id_document_number", "id_document_type"} and number:
            await self._refuse_taken(
                member, "ID document number",
                func.lower(Member.id_document_number) == number.lower(),
                Member.id_document_type.is_not_distinct_from(will_be("id_document_type")),
            )

    async def _refuse_taken(self, member: Member, label: str, *same: Any) -> None:
        other = await self._session.scalar(
            select(Member.member_number).where(*same, Member.id != member.id).limit(1)
        )
        if other is not None:
            raise CannotChange(f"Member {other} already has this {label}.")

    # ── Shared ────────────────────────────────────────────────────────────────

    async def _lock(self, member_id: uuid.UUID) -> Member:
        member = await self._session.scalar(
            select(Member)
            .where(Member.id == member_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if member is None:
            raise NoSuchMember
        if member.status == "exited":
            raise CannotChange(
                "This member has left the SACCO, so their details are kept as they were."
            )
        return member

    @staticmethod
    def _changes(
        member: Member, values: BaseModel, seen: Mapping[str, str | None], stale: str
    ) -> Changes:
        """What differs from the record now. Refuses fields somebody else changed."""
        changes: Changes = {}
        moved: list[str] = []
        for field in type(values).model_fields:
            if field not in values.model_fields_set:
                continue
            now, new = getattr(member, field), getattr(values, field)
            if _plain(now) == _plain(new):
                continue
            if _plain(now) != (seen.get(field) or None):
                moved.append(field)
            changes[field] = (now, new)
        if moved:
            raise CannotChange(f"The member's {_names(moved)} was changed {stale}")
        return changes

    async def _apply(self, member: Member, changes: Changes) -> None:
        if not changes:
            return
        old_email = member.email
        await self._carry_into_waiting_kyc(member, changes)
        try:
            async with self._session.begin_nested():
                for field, (_, new) in changes.items():
                    setattr(member, field, new)
        except IntegrityError as exc:
            # Registered or approved at the same moment, after the check above.
            raise CannotChange(
                "Another member was just given the same email or national ID number."
            ) from exc
        if "email" in changes:
            from app.modules.iam.member_auth.email_change import sign_in_email_changed

            await sign_in_email_changed(self._session, member.id, old_email)
        await self._session.refresh(member)
        _log.info("member.details_changed", member_id=str(member.id), fields=sorted(changes))

    async def _carry_into_waiting_kyc(self, member: Member, changes: Changes) -> None:
        """A KYC submission holds all the member's details as they were when it was sent.

        Approving it later would bring the old value back, so what the member left
        alone follows the correction. What they asked to change stays theirs.
        """
        waiting = await self._session.scalar(
            select(KycSubmission)
            .where(KycSubmission.member_id == member.id, KycSubmission.status == "pending")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if waiting is None:
            return
        for field, (old, new) in changes.items():
            if field in EDITABLE_KYC_FIELDS and _plain(getattr(waiting, field)) == _plain(old):
                setattr(waiting, field, new)

    async def _audit(
        self, member_id: uuid.UUID, operation: str, listed: list[dict[str, Any]], **details: str
    ) -> None:
        await TenantAuditService(self._session).record_as_current_actor(
            table_name="members",
            record_id=member_id,
            operation=operation,
            before_state={c["field"]: c["before"] for c in listed},
            after_state={**{c["field"]: c["after"] for c in listed}, **details},
        )
