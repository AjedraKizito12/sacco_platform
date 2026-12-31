# app/modules/credit/services/query.py
"""Read-only queries used by external callers (fees engine, reporting)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.credit.models import Loan, LoanApplication, LoanInstallment

_log = structlog.get_logger(__name__)

# Loans with a live principal balance — closed/written_off are excluded.
_ACTIVE_LOAN_STATUSES = ("disbursing", "disbursed", "in_arrears")

# Applications sitting in an operator's review queue (a draft isn't submitted
# yet; approved/rejected/withdrawn are already decided).
_AWAITING_DECISION_STATUSES = ("submitted", "under_review")


@dataclass(frozen=True)
class PortfolioSummary:
    """Read-only loan portfolio aggregate for the tenant dashboard."""

    outstanding_principal_total: Decimal
    loans_by_status: dict[str, int]
    members_in_arrears: int


class CreditQueryService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def portfolio_summary(self) -> PortfolioSummary:
        """Aggregate the loan book for the dashboard in three small queries.

        - outstanding_principal_total: SUM(outstanding_principal) over loans
          in an active status (disbursing/disbursed/in_arrears). The snapshot
          column is authoritative for operational balance queries per the
          credit module contract.
        - loans_by_status: count grouped by every loans.status.
        - members_in_arrears: distinct members with at least one in_arrears loan.
        """
        outstanding = await self._session.scalar(
            select(func.coalesce(func.sum(Loan.outstanding_principal), Decimal("0")))
            .where(Loan.status.in_(_ACTIVE_LOAN_STATUSES))
        )

        by_status_result = await self._session.execute(
            select(Loan.status, func.count()).group_by(Loan.status)
        )
        loans_by_status = {row[0]: row[1] for row in by_status_result.all()}

        members_in_arrears = await self._session.scalar(
            select(func.count(func.distinct(Loan.member_id)))
            .where(Loan.status == "in_arrears")
        )

        return PortfolioSummary(
            outstanding_principal_total=Decimal(str(outstanding or 0)),
            loans_by_status=loans_by_status,
            members_in_arrears=int(members_in_arrears or 0),
        )

    async def borrower_of(self, loan_id: uuid.UUID) -> tuple[uuid.UUID, str] | None:
        """(member, loan reference). For the fees module, to say whose penalty it is."""
        row = (
            await self._session.execute(
                select(Loan.member_id, Loan.loan_reference).where(Loan.id == loan_id)
            )
        ).one_or_none()
        return (row.member_id, row.loan_reference) if row is not None else None

    async def loan_references(self, member_id: uuid.UUID) -> dict[uuid.UUID, str]:
        """A member's loans. For the fees module, to list the penalties on them."""
        rows = await self._session.execute(
            select(Loan.id, Loan.loan_reference).where(Loan.member_id == member_id)
        )
        return {row.id: row.loan_reference for row in rows}

    async def count_applications_awaiting_decision(self) -> int:
        """Count loan applications in an operator's review queue.

        Used by the tenant dashboard's "needs attention" panel. Only
        'submitted' and 'under_review' applications await a decision.
        """
        count = await self._session.scalar(
            select(func.count())
            .select_from(LoanApplication)
            .where(LoanApplication.status.in_(_AWAITING_DECISION_STATUSES))
        )
        return int(count or 0)

    async def monthly_disbursements(self, *, since: datetime) -> dict[str, Decimal]:
        """Principal disbursed per calendar month, keyed ``YYYY-MM``.

        Sums ``loans.principal_amount`` grouped by the month of
        ``disbursed_at``, for loans disbursed on or after ``since``. Loans that
        were never disbursed (``disbursed_at IS NULL``) are excluded. Feeds the
        operator dashboard's disbursement-trend chart.
        """
        month = func.to_char(func.date_trunc("month", Loan.disbursed_at), "YYYY-MM")
        rows = await self._session.execute(
            select(month.label("month"), func.sum(Loan.principal_amount).label("total"))
            .where(Loan.disbursed_at.is_not(None), Loan.disbursed_at >= since)
            .group_by(month)
        )
        return {row.month: Decimal(str(row.total or 0)) for row in rows.all()}

    async def find_loans_eligible_for_fee(
        self,
        *,
        as_of_date: date,
        min_days_past_due: int = 0,
    ) -> list[dict[str, Any]]:
        """Return loans with at least one overdue installment.

        Called by the fees engine's schedule job to determine which loans
        are eligible for a penalty fee type.

        Returns:
            List of dicts with keys:
              - loan_id: UUID
              - member_id: UUID
              - outstanding_principal: Decimal
              - days_past_due: int (days since earliest overdue installment)
        """
        rows = list(
            (
                await self._session.execute(
                    select(
                        Loan.id.label("loan_id"),
                        Loan.member_id,
                        Loan.outstanding_principal,
                        func.min(LoanInstallment.due_date).label("earliest_due"),
                    )
                    .join(LoanInstallment, LoanInstallment.loan_id == Loan.id)
                    .where(
                        Loan.status.in_(["disbursed", "in_arrears"]),
                        LoanInstallment.is_superseded.is_(False),
                        LoanInstallment.due_date < as_of_date,
                        LoanInstallment.status.in_(["pending", "partial", "overdue"]),
                    )
                    .group_by(Loan.id, Loan.member_id, Loan.outstanding_principal)
                )
            ).all()
        )

        result = []
        for row in rows:
            days_past_due = (as_of_date - row.earliest_due).days
            if days_past_due >= min_days_past_due:
                result.append(
                    {
                        "loan_id": row.loan_id,
                        "member_id": row.member_id,
                        "outstanding_principal": row.outstanding_principal,
                        "days_past_due": days_past_due,
                    }
                )
        return result
