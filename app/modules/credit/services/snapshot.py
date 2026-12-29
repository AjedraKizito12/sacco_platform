# app/modules/credit/services/snapshot.py
"""LoanSnapshotService — balance-snapshot updates made by background jobs.

Used by the credit beat (interest accrual) and the credit event consumer
(penalties assessed and collected by the fees module). Request-driven updates
live in the disbursement, repayment, write-off and restructuring services.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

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

    async def add_penalty(self, *, schema_name: str, loan_id: uuid.UUID, amount: Decimal) -> bool:
        """Record a penalty the fees module assessed. False when the loan does not exist.

        The schema is named in the SQL because the consumer's connection has no
        search_path; the caller has already checked it against its allowed pattern.
        """
        result = await self._session.execute(
            text(
                f"UPDATE {schema_name}.loans "  # noqa: S608
                "SET accrued_penalties = accrued_penalties + :amount WHERE id = :loan_id"
            ),
            {"amount": amount, "loan_id": loan_id},
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def collect_penalty(
        self, *, schema_name: str, loan_id: uuid.UUID, amount: Decimal
    ) -> bool:
        """Record a penalty payment the fees module collected. False when the loan does not exist."""
        result = await self._session.execute(
            text(
                f"UPDATE {schema_name}.loans "  # noqa: S608
                "SET accrued_penalties = GREATEST(accrued_penalties - :amount, 0), "
                "    total_paid_penalties = total_paid_penalties + :amount "
                "WHERE id = :loan_id"
            ),
            {"amount": amount, "loan_id": loan_id},
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]
