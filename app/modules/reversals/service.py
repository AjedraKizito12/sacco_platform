"""ReversalService — asking for, and carrying out, the reversal of a payment.

The rules live with the money: each owning service has ``check_reversal`` and
``reverse`` (see app/modules/ledger/reversible.py). This one sends a request to the
right service, takes it through maker-checker and writes the audit entries.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Protocol

import structlog
from sqlalchemy import select

from app.core.audit.service import TenantAuditService
from app.core.idempotency import ensure_same_request
from app.core.outbox.publisher import EventPublisher
from app.modules.ledger.reversible import CannotReverse, Reversal, ReversalKind, Reversible
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.models.tenant import TenantApprovalRequest
from app.modules.maker_checker.service import ApprovalService
from app.modules.reversals.schemas import ReversalNote

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

_log = structlog.get_logger(__name__)

OPERATION = "transactions.reverse"

# Under these names the audit log already files each kind with its own area.
_TABLES: dict[ReversalKind, str] = {
    "savings_transaction": "savings_transactions",
    "share_transaction": "share_transactions",
    "fee_collection": "fee_collections",
    "loan_repayment": "loan_repayments",
}


class _Owner(Protocol):
    async def check_reversal(self, transaction_id: uuid.UUID) -> Reversible: ...

    async def reverse(
        self, transaction_id: uuid.UUID, *, reason: str, posted_by: uuid.UUID
    ) -> Reversal: ...


class _Row(Protocol):
    @property
    def id(self) -> Any: ...

    @property
    def journal_entry_id(self) -> Any: ...


class ReversalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _owner(self, kind: str) -> _Owner:
        from app.modules.credit.services.reversal import LoanRepaymentReversalService
        from app.modules.fees.service import FeeCollectionService
        from app.modules.savings.service import SavingsService
        from app.modules.shares.service import ShareService

        owners: dict[str, type[Any]] = {
            "savings_transaction": SavingsService,
            "share_transaction": ShareService,
            "fee_collection": FeeCollectionService,
            "loan_repayment": LoanRepaymentReversalService,
        }
        owner: _Owner = owners[kind](self._session)
        return owner

    async def check(self, kind: str, transaction_id: uuid.UUID) -> Reversible:
        """Lock what owns the transaction and return it, or raise CannotReverse."""
        subject = await self._owner(kind).check_reversal(transaction_id)
        await self._member_name(subject)
        return subject

    async def _member_name(self, subject: Reversible) -> str | None:
        from app.modules.members.service import MemberService

        if subject.member_id is None:
            return None
        member = await MemberService(self._session).get_member(subject.member_id)
        if member.status == "exited":
            # Leaving is final: nobody could put a debt or a balance right afterwards.
            raise CannotReverse(
                f"{member.full_name} has left the SACCO, so this can't be reversed."
            )
        return member.full_name

    async def request(
        self,
        *,
        kind: ReversalKind,
        transaction_id: uuid.UUID,
        reason: str,
        requested_by: uuid.UUID,
        idempotency_key: str,
    ) -> TenantApprovalRequest:
        """Ask for a reversal. Nothing is posted until somebody else approves it.

        Raises CannotReverse when it can't be done now. The owner stays locked until the
        request is saved, so two people asking at once make one request.
        """
        made = await self._session.scalar(
            select(TenantApprovalRequest).where(
                TenantApprovalRequest.operation_type == OPERATION,
                TenantApprovalRequest.payload["idempotency_key"].astext == idempotency_key,
            )
        )
        if made is not None:
            ensure_same_request(
                (made.payload["kind"], kind),
                (made.payload["transaction_id"], str(transaction_id)),
                (made.payload["reason"], reason),
                (made.requested_by, requested_by),
            )
            return made

        subject = await self.check(kind, transaction_id)
        approvals = ApprovalService(self._session)
        key = {"kind": kind, "transaction_id": str(transaction_id)}
        waiting = await approvals.find_pending(OPERATION, key)
        if waiting is not None:
            if waiting.payload["idempotency_key"] == idempotency_key:
                # The same request sent twice at once; the other one got here first.
                return await self._session.get_one(TenantApprovalRequest, waiting.id)
            raise CannotReverse("A reversal of this is already waiting for approval.")

        request = await approvals.submit(
            operation_type=OPERATION,
            payload={
                **key,
                "description": subject.label,
                "member": await self._member_name(subject),
                "amount": str(subject.amount),
                "date": subject.posted_at.date().isoformat(),
                "reason": reason,
                "journal_entry_id": str(subject.journal_entry_id),
                "idempotency_key": idempotency_key,
            },
            requested_by=requested_by,
        )
        await self._audit(
            kind,
            subject,
            before=None,
            after={
                "status": "reversal requested",
                "reason": reason,
                "approval_request_id": str(request.id),
            },
        )
        return await self._session.get_one(TenantApprovalRequest, request.id)

    async def execute(self, approval_request_id: uuid.UUID) -> Reversal:
        """Carry out an approved request. Called only by the executor."""
        request = await self._session.get_one(TenantApprovalRequest, approval_request_id)
        kind: ReversalKind = request.payload["kind"]
        transaction_id = uuid.UUID(request.payload["transaction_id"])
        reason = request.payload["reason"]

        # Everything is judged again: the account, fee or loan may have moved on.
        subject = await self.check(kind, transaction_id)
        done = await self._owner(kind).reverse(
            transaction_id, reason=reason, posted_by=request.requested_by
        )
        await self._audit(
            kind,
            subject,
            before={"status": "posted"},
            after={
                "status": "reversed",
                "reason": reason,
                "reversal_id": str(done.transaction_id),
                "reversal_journal_entry_id": str(done.journal_entry_id),
                "requested_by": str(request.requested_by),
                "approval_request_id": str(approval_request_id),
            },
        )
        await EventPublisher.publish(
            self._session,
            aggregate_type=kind,
            aggregate_id=transaction_id,
            event_type="TransactionReversed",
            payload={
                "kind": kind,
                "transaction_id": str(transaction_id),
                "reversal_id": str(done.transaction_id),
                "amount": str(subject.amount),
            },
        )
        _log.info("reversals.executed", kind=kind, transaction_id=str(transaction_id))
        return done

    async def _audit(
        self,
        kind: ReversalKind,
        subject: Reversible,
        *,
        before: dict[str, Any] | None,
        after: dict[str, Any],
    ) -> None:
        await TenantAuditService(self._session).record_as_current_actor(
            table_name=_TABLES[kind],
            record_id=subject.transaction_id,
            operation="reverse",
            before_state=before,
            after_state={
                **after,
                "amount": str(subject.amount),
                "journal_entry_id": str(subject.journal_entry_id),
            },
        )

    # ── For the lists ─────────────────────────────────────────────────────────

    async def notes(
        self, kind: ReversalKind, rows: Sequence[_Row], *, for_staff: bool
    ) -> dict[uuid.UUID, ReversalNote]:
        """What to show beside each row, by row id. ``rows`` is everything on the
        account, fee or loan, so both halves of a reversal are in it.

        Members see that something was reversed, not why, nor what is still waiting.
        """
        by_entry = {row.journal_entry_id: row.id for row in rows}
        links = await LedgerService(self._session).reversal_links(by_entry)
        notes: dict[uuid.UUID, ReversalNote] = {}
        if for_staff:
            for transaction_id, request_id in (await self._waiting(kind, by_entry.values())).items():
                notes[transaction_id] = ReversalNote(
                    status="pending", approval_request_id=request_id
                )
        for link in links:
            original = by_entry.get(link.reversal_of_id)
            reversal = by_entry.get(link.id)
            reason = link.reversal_reason if for_staff else None
            if original is not None:
                notes[original] = ReversalNote(
                    status="reversed", other_id=reversal, at=link.posted_at, reason=reason
                )
            if reversal is not None:
                notes[reversal] = ReversalNote(
                    status="reversal", other_id=original, at=link.posted_at, reason=reason
                )
        return notes

    async def _waiting(
        self, kind: ReversalKind, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID]:
        requests = await self._session.scalars(
            select(TenantApprovalRequest).where(
                TenantApprovalRequest.operation_type == OPERATION,
                TenantApprovalRequest.status == "pending",
                TenantApprovalRequest.payload["kind"].astext == kind,
            )
        )
        known = set(ids)
        waiting = {uuid.UUID(r.payload["transaction_id"]): r.id for r in requests}
        return {tid: rid for tid, rid in waiting.items() if tid in known}

