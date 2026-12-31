"""LoanPenaltyService: the fee records behind a loan's penalties.

A penalty is a fee charged on a loan. The fee records are the only account of what was
charged, paid and waived; ``loans.accrued_penalties`` and ``total_paid_penalties`` are
worked out from them (LoanSnapshotService.refresh_penalties) in the transaction that
changes them. The credit module settles penalties through this service when a loan
repayment reaches them. Callers hold the loan's lock.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.fees.models import FeeAssessment, FeeCollection
from app.modules.fees.service import FeeCollectionService
from app.modules.ledger.reversible import CannotReverse
from app.modules.ledger.service import LedgerService

_ZERO = Decimal("0")


@dataclass(frozen=True)
class PenaltyPart:
    """What a repayment pays of one penalty."""

    assessment: FeeAssessment
    receivable_account_id: uuid.UUID
    amount: Decimal


class LoanPenaltyService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def totals(self, loan_id: uuid.UUID) -> tuple[Decimal, Decimal]:
        """(still owed, paid) over all penalties of a loan."""
        charged = await self._session.scalar(
            select(func.coalesce(func.sum(FeeAssessment.amount), _ZERO)).where(
                FeeAssessment.target_type == "loan",
                FeeAssessment.target_id == loan_id,
                FeeAssessment.status.in_(("assessed", "partially_paid")),
            )
        )
        row = (
            await self._session.execute(
                select(
                    func.coalesce(func.sum(FeeCollection.amount), _ZERO),
                    func.coalesce(
                        func.sum(FeeCollection.amount).filter(
                            FeeAssessment.status.in_(("assessed", "partially_paid"))
                        ),
                        _ZERO,
                    ),
                )
                .join(FeeAssessment, FeeCollection.fee_assessment_id == FeeAssessment.id)
                .where(FeeAssessment.target_type == "loan", FeeAssessment.target_id == loan_id)
            )
        ).one()
        return (charged or _ZERO) - row[1], row[0]

    async def split(self, loan_id: uuid.UUID, amount: Decimal) -> list[PenaltyPart]:
        """Which penalties ``amount`` pays, oldest first. Locks them."""
        collections = FeeCollectionService(self._session)
        parts = []
        for assessment in await self._session.scalars(
            select(FeeAssessment)
            .where(
                FeeAssessment.target_type == "loan",
                FeeAssessment.target_id == loan_id,
                FeeAssessment.status.in_(("assessed", "partially_paid")),
            )
            .order_by(FeeAssessment.assessed_at, FeeAssessment.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ):
            part = min(amount, await collections.owed(assessment))
            if part <= 0:
                break
            charged = await LedgerService(self._session).get_debit_line(
                assessment.journal_entry_id
            )
            parts.append(PenaltyPart(assessment, charged.account_id, part))
            amount -= part
        return parts

    async def record(
        self,
        parts: list[PenaltyPart],
        *,
        repayment_id: uuid.UUID,
        journal_entry_id: uuid.UUID,
        collected_by: uuid.UUID,
    ) -> None:
        """Mark penalties as paid by a loan repayment, whose own entry has the ledger lines."""
        collections = FeeCollectionService(self._session)
        for part in parts:
            self._session.add(
                FeeCollection(
                    fee_assessment_id=part.assessment.id,
                    amount=part.amount,
                    method="loan_repayment",
                    collected_by=collected_by,
                    journal_entry_id=journal_entry_id,
                    idempotency_key=f"loan-rpy-{repayment_id}-{part.assessment.id}",
                    source_module="credit",
                    source_id=repayment_id,
                )
            )
            await self._session.flush()
            await collections.update_status(part.assessment)

    async def _paid_by(self, repayment_id: uuid.UUID) -> list[tuple[FeeCollection, FeeAssessment]]:
        rows = await self._session.execute(
            select(FeeCollection, FeeAssessment)
            .join(FeeAssessment, FeeCollection.fee_assessment_id == FeeAssessment.id)
            .where(
                FeeCollection.source_module == "credit",
                FeeCollection.source_id == repayment_id,
                FeeCollection.amount > 0,
            )
            .order_by(FeeAssessment.id)
            .with_for_update(of=FeeAssessment)
            .execution_options(populate_existing=True)
        )
        return [(row[0], row[1]) for row in rows]

    async def check_take_back(self, repayment_id: uuid.UUID) -> None:
        """Raise CannotReverse when a penalty this repayment paid was waived since."""
        for _, assessment in await self._paid_by(repayment_id):
            if assessment.status not in ("partially_paid", "paid"):
                raise CannotReverse(
                    f"This repayment paid part of a penalty that is now {assessment.status}, "
                    "so it can't be reversed."
                )

    async def take_back(
        self, repayment_id: uuid.UUID, *, journal_entry_id: uuid.UUID, posted_by: uuid.UUID
    ) -> None:
        """The repayment was reversed by ``journal_entry_id``: its penalties are owed again."""
        await self.check_take_back(repayment_id)
        collections = FeeCollectionService(self._session)
        for paid, assessment in await self._paid_by(repayment_id):
            self._session.add(
                FeeCollection(
                    fee_assessment_id=assessment.id,
                    amount=-paid.amount,
                    method=paid.method,
                    collected_by=posted_by,
                    journal_entry_id=journal_entry_id,
                    idempotency_key=f"reversal-{paid.id}",
                    source_module=paid.source_module,
                    source_id=paid.source_id,
                )
            )
            await self._session.flush()
            await collections.update_status(assessment)
