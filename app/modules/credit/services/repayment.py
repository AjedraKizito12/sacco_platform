# app/modules/credit/services/repayment.py
"""LoanRepaymentService — interest-first allocation, GL posting, closure detection."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

import structlog
from sqlalchemy import select

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

from app.core.idempotency import ensure_same_request
from app.modules.credit.models import Loan, LoanInstallment, LoanRepayment

_log = structlog.get_logger(__name__)

_TERMINAL_STATUSES = frozenset({"closed", "written_off"})


class LoanRepaymentService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def apply_repayment(
        self,
        *,
        loan_id: uuid.UUID,
        amount: Decimal,
        payment_account_id: uuid.UUID,
        posted_by: uuid.UUID,
        narration: str | None = None,
        idempotency_key: str,
        savings_account_id: uuid.UUID | None = None,
        payment_use: Literal["cash_payment", "payroll_clearing"] = "cash_payment",
    ) -> LoanRepayment:
        """Apply a repayment to a loan. Interest first (per installment on a flat loan).

        Steps:
        1. Idempotency guard.
        2. Lock loan row (FOR UPDATE).
        3. Validate loan status.
        4. Allocate: interest → principal → penalties; a flat loan does so for each
           installment in turn. More than is owed is refused.
        5. Post GL entry (balanced double-entry).
        6. Update loan snapshot fields.
        7. Create LoanRepayment row; mark the penalties it paid.
        8. Update installments (oldest-first).
        9. Record the savings statement row, when paid from savings.
        10. Publish outbox events.
        11. Close the loan when nothing is owed any more, penalties included.
        """
        from app.core.outbox import EventPublisher
        from app.modules.credit.services.snapshot import LoanSnapshotService
        from app.modules.fees.penalties import LoanPenaltyService
        from app.modules.ledger.service import LedgerService

        # ── Step 1: Idempotency guard ─────────────────────────────────────────
        existing = await self._session.scalar(
            select(LoanRepayment).where(LoanRepayment.idempotency_key == idempotency_key)
        )
        if existing is not None:
            ensure_same_request(
                (existing.loan_id, loan_id),
                (existing.amount, amount),
                (existing.payment_account_id, payment_account_id),
            )
            _log.info("credit.repayment.idempotent_hit", idempotency_key=idempotency_key)
            return existing

        # ── Step 2: Lock loan row ─────────────────────────────────────────────
        snapshots = LoanSnapshotService(self._session)
        loan = await snapshots.lock(loan_id)
        if loan is None:
            raise ValueError(f"Loan '{loan_id}' not found")

        # ── Step 3: Validate status ───────────────────────────────────────────
        if loan.status in _TERMINAL_STATUSES:
            raise ValueError(
                f"Cannot apply repayment: loan '{loan_id}' is {loan.status}"
            )
        if loan.status == "disbursing":
            raise ValueError(
                f"Cannot apply repayment: loan '{loan_id}' is still disbursing"
            )

        penalties = LoanPenaltyService(self._session)
        penalties_owed, _ = await penalties.totals(loan_id)

        # ── Step 4: Allocation ────────────────────────────────────────────────
        remaining = amount

        interest_applied = principal_applied = Decimal("0")
        if loan.interest_method == "flat":
            # The whole interest is owed from payout. Taking it all first would leave
            # the principal of every installment unpaid, and put a borrower who pays on
            # time in arrears.
            interest_applied, principal_applied = await self._split_by_installment(
                loan, amount
            )
            remaining -= interest_applied + principal_applied

        more_interest = min(remaining, loan.accrued_interest - interest_applied)
        interest_applied += more_interest
        remaining -= more_interest

        more_principal = min(remaining, loan.outstanding_principal - principal_applied)
        principal_applied += more_principal
        remaining -= more_principal

        penalties_applied = min(remaining, penalties_owed)
        remaining -= penalties_applied

        overpayment = remaining

        total_applied = interest_applied + principal_applied + penalties_applied

        # Extra money has no ledger account to go to, so it is refused instead of
        # being taken without a posting.
        if overpayment > Decimal("0"):
            raise ValueError(
                f"The repayment of {amount:,.2f} is more than the "
                f"{total_applied:,.2f} owed on this loan"
            )

        # ── Step 4b: Repayment from member savings — validate before posting ──
        if savings_account_id is not None:
            await self._validate_savings_source(
                loan=loan,
                amount=amount,
                payment_account_id=payment_account_id,
                savings_account_id=savings_account_id,
            )
        else:
            await LedgerService(self._session).require_usable_account(
                payment_account_id, payment_use
            )

        # ── Step 5: Post GL entry ─────────────────────────────────────────────
        # Dr payment_account (cash/bank) for the total applied.
        # Cr principal_receivable for principal_applied (if > 0).
        # Cr interest_receivable for interest_applied (if > 0).
        # Cr the receivable each penalty was charged to, for its part.
        gl_lines: list[dict[str, Any]] = [{
            "account_id": payment_account_id,
            "debit_amount": total_applied,
            "credit_amount": Decimal("0"),
            "sub_ledger_type": "loan",
            "sub_ledger_id": loan.id,
        }]
        if principal_applied > Decimal("0"):
            gl_lines.append({
                "account_id": loan.gl_principal_receivable_id,
                "debit_amount": Decimal("0"),
                "credit_amount": principal_applied,
                "sub_ledger_type": "loan",
                "sub_ledger_id": loan.id,
            })
        if interest_applied > Decimal("0"):
            gl_lines.append({
                "account_id": loan.gl_interest_receivable_id,
                "debit_amount": Decimal("0"),
                "credit_amount": interest_applied,
                "sub_ledger_type": "loan",
                "sub_ledger_id": loan.id,
            })

        paid_penalties = await penalties.split(loan_id, penalties_applied)
        for part in paid_penalties:
            gl_lines.append({
                "account_id": part.receivable_account_id,
                "debit_amount": Decimal("0"),
                "credit_amount": part.amount,
                "sub_ledger_type": "loan",
                "sub_ledger_id": loan.id,
            })

        ledger_svc = LedgerService(self._session)
        journal_entry = await ledger_svc.post_journal_entry(
            reference=f"LOAN-RPY-{loan_id}",
            description=narration or f"Loan repayment: {loan.loan_reference}",
            posted_by=posted_by,
            idempotency_key=f"loan-rpy-{idempotency_key}",
            lines=gl_lines,
        )

        # ── Step 6: Update loan snapshot ──────────────────────────────────────
        loan.accrued_interest -= interest_applied
        loan.outstanding_principal -= principal_applied
        loan.total_paid_interest += interest_applied
        loan.total_paid_principal += principal_applied
        loan.last_repayment_at = datetime.now(UTC)
        loan.last_repayment_amount = amount

        # ── Step 6a: Adjust guarantor liens proportionally ────────────────────
        from app.modules.credit.services.guarantor import GuarantorService  # noqa: PLC0415
        guarantor_svc = GuarantorService(self._session)
        if principal_applied > Decimal("0"):
            await guarantor_svc.adjust_liens(
                loan_id=loan_id,
                principal_applied=principal_applied,
                original_principal=loan.principal_amount,
            )

        # ── Step 7: Create LoanRepayment row ──────────────────────────────────
        repayment = LoanRepayment(
            loan_id=loan_id,
            amount=amount,
            principal_applied=principal_applied,
            interest_applied=interest_applied,
            penalties_applied=penalties_applied,
            overpayment=overpayment,
            payment_account_id=payment_account_id,
            journal_entry_id=journal_entry.id,
            posted_by=posted_by,
            narration=narration,
            idempotency_key=idempotency_key,
        )
        self._session.add(repayment)
        await self._session.flush()

        # The penalties' own records say they are paid; the loan's figures follow them.
        await penalties.record(
            paid_penalties,
            repayment_id=repayment.id,
            journal_entry_id=journal_entry.id,
            collected_by=posted_by,
        )
        loan.accrued_penalties, loan.total_paid_penalties = await penalties.totals(loan_id)

        # ── Step 8: Update installments ───────────────────────────────────────
        await self._update_installments(
            loan_id=loan_id,
            interest_to_allocate=interest_applied,
            principal_to_allocate=principal_applied,
        )

        # ── Step 9: Record savings statement row ─────────────────────────────
        if savings_account_id is not None:
            from app.modules.savings.service import SavingsService

            savings_svc = SavingsService(self._session)
            await savings_svc.record_external_debit(
                savings_account_id=savings_account_id,
                amount=amount,
                journal_entry_id=journal_entry.id,
                source_module="credit",
                source_id=loan.id,
                narration=narration or f"Loan repayment: {loan.loan_reference}",
                idempotency_key=f"loan-rpy-savings-{idempotency_key}",
            )

        # ── Step 10: Publish outbox events ────────────────────────────────────
        await EventPublisher.publish(
            self._session,
            aggregate_type="loan",
            aggregate_id=loan_id,
            event_type="LoanRepaymentPosted",
            payload={
                "repayment_id": str(repayment.id),
                "loan_id": str(loan_id),
                "amount": str(amount),
                "interest_applied": str(interest_applied),
                "principal_applied": str(principal_applied),
                "penalties_applied": str(penalties_applied),
                "overpayment": str(overpayment),
                # For the member receipt (app/modules/members/receipts.py).
                "member_id": str(loan.member_id),
                "loan_ending": loan.loan_reference[-4:],
            },
        )

        # ── Step 11: Close it when nothing is owed any more ───────────────────
        is_closed = await snapshots.close_if_settled(loan)
        await self._session.flush()

        _log.info(
            "credit.repayment.posted",
            loan_id=str(loan_id),
            amount=str(amount),
            interest_applied=str(interest_applied),
            principal_applied=str(principal_applied),
            penalties_applied=str(penalties_applied),
            closed=is_closed,
        )
        return repayment

    async def _validate_savings_source(
        self,
        *,
        loan: Loan,
        amount: Decimal,
        payment_account_id: uuid.UUID,
        savings_account_id: uuid.UUID,
    ) -> None:
        """A repayment taken from savings must keep the GL and the member's
        savings statement in step: the account is the borrower's, the GL debit
        is that product's liability account, and the lien-aware available balance
        covers it."""
        from app.modules.savings.service import SavingsService  # noqa: PLC0415

        savings_svc = SavingsService(self._session)
        account = await savings_svc.get_account(savings_account_id)
        if account.member_id != loan.member_id:
            raise ValueError(
                f"Savings account '{savings_account_id}' does not belong to the borrower"
            )
        if payment_account_id != account.liability_account_id:
            raise ValueError(
                "A repayment from savings must debit the savings product's "
                "liability account"
            )
        # A payout may be pledging the same savings right now.
        await savings_svc.lock_accounts([savings_account_id])
        available = await savings_svc.get_available_balance(savings_account_id)
        if amount > available:
            raise ValueError(
                f"Insufficient available balance in savings account "
                f"'{savings_account_id}': {available} < {amount}"
            )

    async def _split_by_installment(
        self, loan: Loan, amount: Decimal
    ) -> tuple[Decimal, Decimal]:
        """(interest, principal) when the oldest installments are paid in full first."""
        interest = principal = Decimal("0")
        for inst in await self._session.scalars(
            select(LoanInstallment)
            .where(
                LoanInstallment.loan_id == loan.id,
                LoanInstallment.is_superseded.is_(False),
            )
            .order_by(LoanInstallment.period_number)
            .with_for_update()
        ):
            # Never more than the loan itself owes: part may have been written off.
            interest += min(
                amount - interest - principal,
                inst.interest_due - inst.interest_paid,
                loan.accrued_interest - interest,
            )
            principal += min(
                amount - interest - principal,
                inst.principal_due - inst.principal_paid,
                loan.outstanding_principal - principal,
            )
        return interest, principal

    async def _update_installments(
        self,
        *,
        loan_id: uuid.UUID,
        interest_to_allocate: Decimal,
        principal_to_allocate: Decimal,
    ) -> None:
        """Allocate interest and principal to oldest pending/partial/overdue installments."""
        result = await self._session.execute(
            select(LoanInstallment)
            .where(
                LoanInstallment.loan_id == loan_id,
                LoanInstallment.is_superseded.is_(False),
                LoanInstallment.status.in_(["pending", "partial", "overdue"]),
            )
            .order_by(LoanInstallment.period_number)
            .with_for_update()
        )
        installments = list(result.scalars().all())

        now = datetime.now(UTC)

        for inst in installments:
            if interest_to_allocate <= Decimal("0") and principal_to_allocate <= Decimal("0"):
                break

            # Allocate interest first to this installment
            interest_remaining_on_inst = inst.interest_due - inst.interest_paid
            interest_for_inst = min(interest_to_allocate, interest_remaining_on_inst)
            if interest_for_inst > Decimal("0"):
                inst.interest_paid += interest_for_inst
                interest_to_allocate -= interest_for_inst

            # Then allocate principal to this installment
            principal_remaining_on_inst = inst.principal_due - inst.principal_paid
            principal_for_inst = min(principal_to_allocate, principal_remaining_on_inst)
            if principal_for_inst > Decimal("0"):
                inst.principal_paid += principal_for_inst
                principal_to_allocate -= principal_for_inst

            # Determine new status
            fully_paid_interest = inst.interest_paid >= inst.interest_due
            fully_paid_principal = inst.principal_paid >= inst.principal_due
            if fully_paid_interest and fully_paid_principal:
                inst.status = "paid"
                inst.paid_at = now
            elif inst.interest_paid > Decimal("0") or inst.principal_paid > Decimal("0"):
                inst.status = "partial"

    async def list_repayments(self, loan_id: uuid.UUID) -> list[LoanRepayment]:
        """Return all repayments for a loan, newest first."""
        result = await self._session.execute(
            select(LoanRepayment)
            .where(LoanRepayment.loan_id == loan_id)
            .order_by(LoanRepayment.created_at.desc())
        )
        return list(result.scalars().all())
