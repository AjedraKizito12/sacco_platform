"""FeeWaiverService: forgiving what is still owed on a fee or a loan penalty.

Somebody asks, somebody else approves (``fees.waive``, app/modules/fees/executors.py).
Both steps lock the fee first, like taking and reversing its payments do, so only one
of them happens at a time. What was already paid stays paid.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select

from app.core.audit.service import TenantAuditService
from app.core.idempotency import ensure_same_request
from app.core.outbox.publisher import EventPublisher
from app.modules.fees.models import FeeAssessment, FeeType
from app.modules.fees.service import WAIVE_OPERATION, FeeCollectionService
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.models.tenant import TenantApprovalRequest
from app.modules.maker_checker.registry import ExecutionBlocked
from app.modules.maker_checker.service import ApprovalService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_log = structlog.get_logger(__name__)

_ZERO = Decimal("0")


class CannotWaive(ExecutionBlocked):
    """The fee can't be waived as things stand. The message is for staff.

    Raised before anything is written, so a waiting request stays pending.
    """


class NothingToWaive(CannotWaive):
    """No such fee (HTTP 404)."""

    def __init__(self) -> None:
        super().__init__("Fee not found")


@dataclass(frozen=True)
class Waivable:
    """A fee with something still owed on it, locked."""

    assessment: FeeAssessment
    fee_name: str
    owed: Decimal


class FeeWaiverService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def check(self, assessment_id: uuid.UUID) -> Waivable:
        """Lock the fee and say what is owed on it, or raise CannotWaive."""
        collections = FeeCollectionService(self._session)
        assessment = await collections.lock_assessment(assessment_id)
        if assessment is None:
            raise NothingToWaive
        if assessment.status not in ("assessed", "partially_paid"):
            raise CannotWaive(f"This fee is already {assessment.status}, so nothing can be waived.")
        fee_type = await self._session.get_one(FeeType, assessment.fee_type_id)
        return Waivable(assessment, fee_type.name, await collections.owed(assessment))

    async def _payer(self, assessment: FeeAssessment) -> tuple[str | None, str | None]:
        """(member's name, loan reference) for the approver."""
        from app.modules.credit.services.query import CreditQueryService
        from app.modules.members.service import MemberService

        member_id: uuid.UUID | None = None
        loan_reference: str | None = None
        if assessment.target_type == "member":
            member_id = assessment.target_id
        elif assessment.target_type == "loan":
            found = await CreditQueryService(self._session).borrower_of(assessment.target_id)
            if found is not None:
                member_id, loan_reference = found
        if member_id is None:
            return None, loan_reference
        try:
            member = await MemberService(self._session).get_member(member_id)
        except ValueError:
            return None, loan_reference
        return member.full_name, loan_reference

    async def request(
        self,
        *,
        assessment_id: uuid.UUID,
        reason: str,
        requested_by: uuid.UUID,
        idempotency_key: str,
    ) -> TenantApprovalRequest:
        """Ask for the rest of a fee to be waived. Nothing changes until it is approved."""
        made = await self._session.scalar(
            select(TenantApprovalRequest).where(
                TenantApprovalRequest.operation_type == WAIVE_OPERATION,
                TenantApprovalRequest.payload["idempotency_key"].astext == idempotency_key,
            )
        )
        if made is not None:
            ensure_same_request(
                (made.payload["assessment_id"], str(assessment_id)),
                (made.payload["reason"], reason),
                (made.requested_by, requested_by),
            )
            return made

        subject = await self.check(assessment_id)
        approvals = ApprovalService(self._session)
        key = {"assessment_id": str(assessment_id)}
        waiting = await approvals.find_pending(WAIVE_OPERATION, key)
        if waiting is not None:
            if waiting.payload["idempotency_key"] == idempotency_key:
                # The same request sent twice at once; the other one got here first.
                return await self._session.get_one(TenantApprovalRequest, waiting.id)
            raise CannotWaive("A waiver of this fee is already waiting for approval.")

        member, loan_reference = await self._payer(subject.assessment)
        request = await approvals.submit(
            operation_type=WAIVE_OPERATION,
            payload={
                **key,
                "fee": subject.fee_name,
                "member": member,
                "loan": loan_reference,
                "amount": str(subject.owed),
                "fee_amount": str(subject.assessment.amount),
                "already_paid": str(subject.assessment.amount - subject.owed),
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
            requested_by=requested_by,
        )
        await self._audit(
            assessment_id,
            before=None,
            after={
                "status": "waiver requested",
                "amount": str(subject.owed),
                "reason": reason,
                "approval_request_id": str(request.id),
            },
        )
        return await self._session.get_one(TenantApprovalRequest, request.id)

    async def execute(self, approval_request_id: uuid.UUID) -> FeeAssessment:
        """Carry out an approved waiver. Called only by the executor.

        Waives what is owed now: less than was asked if some of it was paid meanwhile,
        never more, because the approver agreed to the amount on the request.
        """
        request = await self._session.get_one(TenantApprovalRequest, approval_request_id)
        payload = request.payload
        subject = await self.check(uuid.UUID(payload["assessment_id"]))
        assessment, owed = subject.assessment, subject.owed
        if owed > Decimal(payload["amount"]):
            raise CannotWaive(
                f"{owed:,.2f} is owed on this fee now, more than the "
                f"{Decimal(payload['amount']):,.2f} this request is for. "
                "Reject it and ask for a new waiver."
            )

        before = {"status": assessment.status, "owed": str(owed)}
        entry = await self._post(subject, reason=payload["reason"], posted_by=request.requested_by)
        assessment.status = "waived"
        assessment.waived_amount = owed
        assessment.waived_at = datetime.now(UTC)
        assessment.waived_by = request.requested_by
        assessment.waiver_reason = payload["reason"]
        assessment.waiver_journal_entry_id = entry
        await self._session.flush()

        if assessment.target_type == "loan":
            from app.modules.credit.services.snapshot import LoanSnapshotService

            await LoanSnapshotService(self._session).waive_penalty(
                loan_id=assessment.target_id, amount=owed
            )

        await self._audit(
            assessment.id,
            before=before,
            after={
                "status": "waived",
                "amount": str(owed),
                "reason": payload["reason"],
                "journal_entry_id": str(entry),
                "requested_by": str(request.requested_by),
                "approval_request_id": str(approval_request_id),
            },
        )
        await EventPublisher.publish(
            self._session,
            aggregate_type="fee_assessment",
            aggregate_id=assessment.id,
            event_type="FeeWaived",
            payload={
                "assessment_id": str(assessment.id),
                "target_type": assessment.target_type,
                "target_id": str(assessment.target_id),
                "amount": str(owed),
            },
        )
        _log.info("fees.waived", assessment_id=str(assessment.id), amount=str(owed))
        return assessment

    async def _post(self, subject: Waivable, *, reason: str, posted_by: uuid.UUID) -> uuid.UUID:
        """Take the income back and clear the receivable, on the accounts the fee was
        charged to, whatever its fee type says today."""
        ledger = LedgerService(self._session)
        assessment = subject.assessment
        charged = await ledger.get_journal_entry(assessment.journal_entry_id)
        receivable = next(line for line in charged.lines if line.debit_amount > 0)
        income = next(line for line in charged.lines if line.credit_amount > 0)
        sub_ledger = (
            {"sub_ledger_type": "loan", "sub_ledger_id": assessment.target_id}
            if assessment.target_type == "loan"
            else {}
        )
        entry = await ledger.post_journal_entry(
            reference=f"FEE-WAIVE-{assessment.id}",
            description=f"Fee waived: {subject.fee_name} ({reason})",
            posted_by=posted_by,
            idempotency_key=f"fee-waive-{assessment.id}",
            lines=[
                {
                    "account_id": income.account_id,
                    "debit_amount": subject.owed,
                    "credit_amount": _ZERO,
                    **sub_ledger,
                },
                {
                    "account_id": receivable.account_id,
                    "debit_amount": _ZERO,
                    "credit_amount": subject.owed,
                    **sub_ledger,
                },
            ],
        )
        entry_id: uuid.UUID = entry.id
        return entry_id

    async def waiting_request(self, assessment_id: uuid.UUID) -> uuid.UUID | None:
        """The open waiver request of a fee, if any."""
        waiting = await ApprovalService(self._session).find_pending(
            WAIVE_OPERATION, {"assessment_id": str(assessment_id)}
        )
        return waiting.id if waiting else None

    async def _audit(
        self, assessment_id: uuid.UUID, *, before: dict[str, Any] | None, after: dict[str, Any]
    ) -> None:
        await TenantAuditService(self._session).record_as_current_actor(
            table_name="fee_assessments",
            record_id=assessment_id,
            operation="waive",
            before_state=before,
            after_state=after,
        )
