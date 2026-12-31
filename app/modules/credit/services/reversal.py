# app/modules/credit/services/reversal.py
"""LoanRepaymentReversalService — puts a loan back to where it was before its latest
repayment: balance, schedule, status and guarantor holds, in one transaction."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.credit.models import (
    Loan,
    LoanGuarantor,
    LoanGuarantorLien,
    LoanInstallment,
    LoanRepayment,
    LoanRestructuring,
)
from app.modules.credit.services.snapshot import LoanSnapshotService
from app.modules.fees.penalties import LoanPenaltyService
from app.modules.ledger.models import JournalEntry
from app.modules.ledger.reversible import CannotReverse, NothingToReverse, Reversal, Reversible
from app.modules.ledger.service import LedgerService
from app.modules.savings.models import SavingsTransaction
from app.modules.savings.service import SavingsService

_log = structlog.get_logger(__name__)

_ZERO = Decimal("0")
_MONEY = Decimal("0.0001")


@dataclass
class _Plan:
    loan: Loan
    repayment: LoanRepayment
    # The other repayments that still count, oldest first.
    remaining: list[LoanRepayment]
    # What each guarantor's hold must become.
    holds: list[tuple[LoanGuarantorLien, LoanGuarantor, Decimal]]


class LoanRepaymentReversalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def standing_repayments(self, loan_id: uuid.UUID) -> list[LoanRepayment]:
        """Repayments that still count, oldest first: not reversed, nor a reversal."""
        rows = list(
            await self._session.scalars(
                select(LoanRepayment)
                .where(LoanRepayment.loan_id == loan_id, LoanRepayment.amount > 0)
                .order_by(LoanRepayment.created_at, LoanRepayment.id)
            )
        )
        links = await LedgerService(self._session).reversal_links(
            r.journal_entry_id for r in rows
        )
        reversed_ids = {link.reversal_of_id for link in links}
        return [r for r in rows if r.journal_entry_id not in reversed_ids]

    async def check_reversal(self, transaction_id: uuid.UUID) -> Reversible:
        """Lock the loan and its guarantors' savings; return the repayment if it can be
        reversed."""
        plan = await self._plan(transaction_id)
        return Reversible(
            transaction_id=plan.repayment.id,
            journal_entry_id=plan.repayment.journal_entry_id,
            member_id=plan.loan.member_id,
            amount=plan.repayment.amount,
            label=f"Repayment of loan {plan.loan.loan_reference}",
            posted_at=plan.repayment.created_at,
        )

    async def _plan(self, transaction_id: uuid.UUID) -> _Plan:
        repayment = await self._session.get(LoanRepayment, transaction_id)
        if repayment is None:
            raise NothingToReverse
        loan = await self._session.scalar(
            select(Loan)
            .where(Loan.id == repayment.loan_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert loan is not None  # noqa: S101 — foreign key
        await LedgerService(self._session).require_not_reversed(repayment.journal_entry_id)

        standing = await self.standing_repayments(loan.id)
        if standing[-1].id != repayment.id:
            raise CannotReverse(
                "Only the latest repayment of a loan can be reversed. Reverse the later "
                "ones first."
            )
        if loan.status not in ("disbursed", "in_arrears", "closed"):
            raise CannotReverse(f"This loan is {loan.status.replace('_', ' ')}.")
        if repayment.overpayment > 0:
            raise CannotReverse(
                "This repayment took in more than was owed, and the extra was never posted "
                "to the ledger. Correct it with a manual journal entry."
            )

        await LoanPenaltyService(self._session).check_take_back(repayment.id)

        # A write-off, recovery or new schedule worked from the balance this repayment left.
        write_offs = list(
            await self._session.scalars(
                select(JournalEntry.posted_at).where(
                    JournalEntry.reference.in_([f"LOAN-WO-{loan.id}", f"LOAN-REC-{loan.id}"])
                )
            )
        )
        if any(posted_at >= repayment.created_at for posted_at in write_offs):
            raise CannotReverse(
                "Part of this loan was written off or recovered after the repayment, so it "
                "can't be reversed."
            )
        restructured = await self._last_restructuring(loan.id)
        if restructured is not None and restructured.executed_at >= repayment.created_at:
            raise CannotReverse(
                "The loan's terms were changed after this repayment, so it can't be reversed."
            )

        return _Plan(
            loan=loan,
            repayment=repayment,
            remaining=standing[:-1],
            holds=await self._holds(loan, standing[:-1], written_off=bool(write_offs)),
        )

    async def _last_restructuring(self, loan_id: uuid.UUID) -> LoanRestructuring | None:
        row: LoanRestructuring | None = await self._session.scalar(
            select(LoanRestructuring)
            .where(LoanRestructuring.loan_id == loan_id)
            .order_by(LoanRestructuring.executed_at.desc())
            .limit(1)
        )
        return row

    async def _holds(
        self, loan: Loan, remaining: list[LoanRepayment], *, written_off: bool
    ) -> list[tuple[LoanGuarantorLien, LoanGuarantor, Decimal]]:
        """Each hold as the remaining repayments alone would have left it."""
        rows = (
            await self._session.execute(
                select(LoanGuarantorLien, LoanGuarantor)
                .join(LoanGuarantor, LoanGuarantorLien.loan_guarantor_id == LoanGuarantor.id)
                .where(LoanGuarantor.loan_id == loan.id)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not rows:
            return []
        if written_off:
            # A write-off lets the guarantors go and a recovery holds them for another
            # amount, so what they owed before can't be worked out again.
            raise CannotReverse(
                "Part of this guaranteed loan was written off or recovered, so its "
                "guarantors' holds can't be put back."
            )

        savings = SavingsService(self._session)
        await savings.lock_accounts([lien.savings_account_id for lien, _ in rows])
        holds = []
        for lien, guarantor in rows:
            hold = lien.original_lien
            for r in remaining:
                # The same step as GuarantorService.adjust_liens, rounded as stored.
                paid_off = lien.original_lien * (r.principal_applied / loan.principal_amount)
                hold = max(_ZERO, hold - paid_off).quantize(_MONEY, rounding=ROUND_HALF_UP)
            more = hold - (lien.current_lien if lien.is_active else _ZERO)
            if more > 0:
                await self._require_can_cover(guarantor, lien, more)
            holds.append((lien, guarantor, hold))
        return holds

    async def _require_can_cover(
        self, guarantor: LoanGuarantor, lien: LoanGuarantorLien, more: Decimal
    ) -> None:
        from app.modules.members.service import MemberService

        member = await MemberService(self._session).get_member(guarantor.guarantor_member_id)
        if member.status == "exited":
            raise CannotReverse(
                f"{member.full_name} guaranteed this loan and has since left the SACCO, so "
                "the guarantee can't be put back."
            )
        free = await SavingsService(self._session).get_available_balance(lien.savings_account_id)
        if free < more:
            raise CannotReverse(
                f"{member.full_name} guaranteed this loan. Reversing the repayment would hold "
                f"{more:,.2f} more of their savings, but only {max(free, _ZERO):,.2f} is free."
            )

    async def reverse(
        self, transaction_id: uuid.UUID, *, reason: str, posted_by: uuid.UUID
    ) -> Reversal:
        """Take back the latest repayment of a loan. Only from an approved reversal."""
        plan = await self._plan(transaction_id)
        loan, repayment = plan.loan, plan.repayment

        entry = await LedgerService(self._session).reverse_journal_entry(
            repayment.journal_entry_id, reason=reason, posted_by=posted_by
        )

        loan.accrued_interest += repayment.interest_applied
        loan.outstanding_principal += repayment.principal_applied
        loan.total_paid_interest -= repayment.interest_applied
        loan.total_paid_principal -= repayment.principal_applied
        previous = plan.remaining[-1] if plan.remaining else None
        loan.last_repayment_at = previous.created_at if previous else None
        loan.last_repayment_amount = previous.amount if previous else None
        loan.closed_at = None

        behind = await self._restore_schedule(plan)
        loan.status = "in_arrears" if behind else "disbursed"

        for lien, guarantor, hold in plan.holds:
            lien.current_lien = hold
            lien.is_active = True
            if guarantor.status == "released":
                guarantor.status = "accepted"
                guarantor.released_at = None

        row = LoanRepayment(
            loan_id=loan.id,
            amount=-repayment.amount,
            principal_applied=-repayment.principal_applied,
            interest_applied=-repayment.interest_applied,
            penalties_applied=-repayment.penalties_applied,
            overpayment=_ZERO,
            payment_account_id=repayment.payment_account_id,
            journal_entry_id=entry.id,
            posted_by=posted_by,
            narration=f"Reversal of repayment of {repayment.created_at:%d %b %Y}",
            idempotency_key=f"reversal-{repayment.id}",
        )
        self._session.add(row)
        await self._session.flush()
        await LoanPenaltyService(self._session).take_back(
            repayment.id, journal_entry_id=entry.id, posted_by=posted_by
        )
        await LoanSnapshotService(self._session).refresh_penalties(loan.id)

        # Taken from the member's savings: it goes back there.
        if await self._session.scalar(
            select(SavingsTransaction.id).where(
                SavingsTransaction.journal_entry_id == repayment.journal_entry_id
            )
        ):
            await SavingsService(self._session).record_reversal(
                original_entry_id=repayment.journal_entry_id,
                reversal_entry_id=entry.id,
                posted_by=posted_by,
            )

        _log.info(
            "credit.repayment.reversed",
            loan_id=str(loan.id),
            repayment_id=str(repayment.id),
            amount=str(repayment.amount),
            loan_status=loan.status,
        )
        return Reversal(transaction_id=row.id, journal_entry_id=entry.id)

    async def _restore_schedule(self, plan: _Plan) -> bool:
        """Take the repayment off the installments, last paid first. That undoes exactly
        what LoanRepaymentService did, which fills them first to last.

        Returns whether an installment is now past due.
        """
        installments = list(
            await self._session.scalars(
                select(LoanInstallment)
                .where(
                    LoanInstallment.loan_id == plan.loan.id,
                    LoanInstallment.is_superseded.is_(False),
                )
                .order_by(LoanInstallment.period_number.desc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        interest = await self._scheduled_part(plan, installments, "interest")
        principal = await self._scheduled_part(plan, installments, "principal")
        today = date.today()
        behind = False
        for inst in installments:
            interest_off = min(interest, inst.interest_paid)
            principal_off = min(principal, inst.principal_paid)
            inst.interest_paid -= interest_off
            inst.principal_paid -= principal_off
            interest -= interest_off
            principal -= principal_off

            owed = (
                inst.interest_paid < inst.interest_due or inst.principal_paid < inst.principal_due
            )
            if interest_off or principal_off:
                inst.paid_at = None
                if inst.due_date < today:
                    inst.status = "overdue"
                elif inst.interest_paid or inst.principal_paid:
                    inst.status = "partial"
                else:
                    inst.status = "pending"
            behind = behind or (owed and inst.due_date < today)
        return behind

    async def _scheduled_part(
        self, plan: _Plan, installments: list[LoanInstallment], stream: str
    ) -> Decimal:
        """How much of the repayment's interest or principal is on the schedule.

        All of it, unless it was more than the schedule had left: after a change of
        terms, interest from before it is paid against the new installments too.
        """
        applied: Decimal = getattr(plan.repayment, f"{stream}_applied")
        paid = sum((getattr(i, f"{stream}_paid") for i in installments), _ZERO)
        due = sum((getattr(i, f"{stream}_due") for i in installments), _ZERO)
        if paid < due:
            return applied
        last = await self._last_restructuring(plan.loan.id)
        if last is None:
            return min(applied, paid)
        # Installments already paid when the terms changed keep what they had.
        room = sum(
            (getattr(i, f"{stream}_due") for i in installments if i.restructuring_id == last.id),
            _ZERO,
        )
        before = sum(
            (
                getattr(r, f"{stream}_applied")
                for r in plan.remaining
                if r.created_at >= last.executed_at
            ),
            _ZERO,
        )
        return max(_ZERO, min(applied, room - before))
