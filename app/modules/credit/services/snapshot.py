# app/modules/credit/services/snapshot.py
"""LoanSnapshotService — balance-snapshot updates that start outside this module.

Used by the credit beat (interest accrual) and by the fees module whenever a penalty is
charged, paid, waived or taken back. All others live in the disbursement, repayment,
reversal, write-off and restructuring services.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox.publisher import EventPublisher
from app.modules.credit.models import Loan, LoanInstallment
from app.modules.ledger.service import LedgerService


class LoanSnapshotService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def accrue_interest(
        self,
        *,
        loan: Loan,
        installment: LoanInstallment,
        amount: Decimal,
        posted_by: uuid.UUID,
        idempotency_key: str,
    ) -> None:
        """Post one period's interest to the GL and add it to the loan snapshot."""
        await LedgerService(self._session).post_journal_entry(
            reference=f"LOAN-ACCRUE-{loan.id}-P{installment.period_number}",
            description=(
                f"Interest accrual: {loan.loan_reference}"
                f" period {installment.period_number}"
            ),
            posted_by=posted_by,
            idempotency_key=idempotency_key,
            lines=[
                {
                    "account_id": loan.gl_interest_receivable_id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
                {
                    "account_id": loan.gl_interest_income_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
            ],
        )
        loan.accrued_interest = loan.accrued_interest + amount

    async def lock(self, loan_id: uuid.UUID) -> Loan | None:
        """Lock a loan. Whoever changes one of its penalties takes this lock before the
        fee's own, as a repayment does, so the two can't wait for each other."""
        loan: Loan | None = await self._session.scalar(
            select(Loan)
            .where(Loan.id == loan_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return loan

    async def refresh_penalties(self, loan_id: uuid.UUID, *, reopen: bool = False) -> None:
        """Work out a loan's penalties again from its fee records, and close it when
        nothing is owed any more.

        Called in the transaction that charged, collected, waived or took back a penalty.
        ``reopen``: a payment was taken back, so a closed loan that owes it runs again.
        """
        from app.modules.fees.penalties import LoanPenaltyService

        await self._session.flush()
        loan = await self.lock(loan_id)
        if loan is None:
            return
        owed, paid = await LoanPenaltyService(self._session).totals(loan_id)
        loan.accrued_penalties = owed
        loan.total_paid_penalties = paid
        if reopen and loan.status == "closed" and owed > 0:
            # Its installments are all paid, so it is not behind.
            loan.status = "disbursed"
            loan.closed_at = None
        await self.close_if_settled(loan)
        await self._session.flush()

    async def close_if_settled(self, loan: Loan) -> bool:
        """Close a running loan that owes no principal, interest or penalties."""
        if (
            loan.status not in ("disbursed", "in_arrears")
            or loan.outstanding_principal > 0
            or loan.accrued_interest > 0
            or loan.accrued_penalties > 0
        ):
            return False
        from app.modules.credit.services.guarantor import GuarantorService

        loan.status = "closed"
        loan.closed_at = datetime.now(UTC)
        await GuarantorService(self._session).release_liens(loan_id=loan.id)
        await EventPublisher.publish(
            self._session,
            aggregate_type="loan",
            aggregate_id=loan.id,
            event_type="LoanClosed",
            payload={
                "loan_id": str(loan.id),
                "loan_reference": loan.loan_reference,
                "closed_at": loan.closed_at.isoformat(),
            },
        )
        return True
