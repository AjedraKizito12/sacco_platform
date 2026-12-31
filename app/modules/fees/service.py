from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import func, select

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.members.models import Member

from app.core.idempotency import ensure_same_request
from app.modules.credit.services.query import CreditQueryService
from app.modules.credit.services.snapshot import LoanSnapshotService
from app.modules.fees.models import FeeAssessment, FeeCollection, FeeType
from app.modules.ledger.reversible import CannotReverse, NothingToReverse, Reversal, Reversible

_log = structlog.get_logger(__name__)

_SYSTEM_ACTOR = uuid.UUID("00000000-0000-0000-0000-000000000000")

# The approval operation of FeeWaiverService (app/modules/fees/waivers.py).
WAIVE_OPERATION = "fees.waive"


def loan_sub_ledger(target_type: str, target_id: uuid.UUID) -> dict[str, object]:
    """A penalty's ledger lines carry its loan; other fees carry nothing."""
    if target_type != "loan":
        return {}
    return {"sub_ledger_type": "loan", "sub_ledger_id": target_id}


async def resolve_fee_type_code(session: AsyncSession, *, code: str | None, name: str) -> str:
    """The given code if it is free; without one, a code made from the name.

    "Late payment penalty" becomes LATE_PAYMENT_PENALTY. Raises ValueError when
    the code (or, for a generated one, the name) already exists.
    """
    if code is not None:
        if await session.scalar(select(FeeType.id).where(FeeType.code == code)) is not None:
            raise ValueError(f"FeeType with code '{code}' already exists")
        return code

    same_name = select(FeeType.id).where(func.lower(FeeType.name) == name.strip().lower())
    if await session.scalar(same_name) is not None:
        raise ValueError(f"A fee type named '{name}' already exists")
    base = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:36].rstrip("_") or "FEE"
    taken = set((await session.scalars(select(FeeType.code))).all())
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}_{n}", n + 1
    return candidate


# A second yearly charge this soon after the first is probably not intended.
_CHARGES_CLOSE_TOGETHER = timedelta(days=60)


class FeeChargingNotAllowed(ValueError):
    """This fee cannot be put on, or moved within, a charging schedule."""


@dataclass(frozen=True)
class ChargingPreview:
    first_charge_on: date
    period_start: date
    period_end: date
    next_charge_on: date
    next_charge_soon: bool
    active_members: int
    members_to_charge: int
    amount_each: Decimal
    total: Decimal
    currency: str


class ScheduledFeeService:
    """Who a scheduled fee charges, and the admin's go-ahead to start.

    The daily job and the preview share members_due(), so the preview counts
    exactly the members the job would charge.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _yearly_date(fee_type: FeeType, year: int) -> date:
        config = fee_type.schedule_config or {}
        return date(year, int(config.get("month", 1)), int(config.get("day", 1)))

    @classmethod
    def cycle(cls, fee_type: FeeType, on: date) -> tuple[date, date]:
        """The yearly period that contains ``on``."""
        start = cls._yearly_date(fee_type, on.year)
        if start > on:
            start = cls._yearly_date(fee_type, on.year - 1)
        return start, cls._yearly_date(fee_type, start.year + 1)

    @classmethod
    def next_scheduled_date(cls, fee_type: FeeType, today: date) -> date:
        this_year = cls._yearly_date(fee_type, today.year)
        return this_year if this_year >= today else cls._yearly_date(fee_type, today.year + 1)

    async def _split_due(
        self, fee_type: FeeType, on: date
    ) -> tuple[list[Member], list[Member]]:
        """(active members, those of them a run on that day would charge)."""
        from app.modules.members.service import MemberService

        period_start, _ = self.cycle(fee_type, on)
        members = await MemberService(self._session).list_members(status="active")
        rows = (
            await self._session.execute(
                select(
                    FeeAssessment.target_id,
                    FeeAssessment.period_start,
                    FeeAssessment.period_end,
                    FeeAssessment.status,
                )
                .where(
                    FeeAssessment.fee_type_id == fee_type.id,
                    FeeAssessment.target_type == "member",
                )
                .order_by(FeeAssessment.period_start)
            )
        ).all()
        # Already on file for this period, whatever became of it (even waived).
        done = {r.target_id for r in rows if r.period_start == period_start}
        covered_until = {
            r.target_id: r.period_end
            for r in rows
            if r.status in ("assessed", "partially_paid", "paid")
        }

        def is_due(member: Member) -> bool:
            if member.id in done:
                return False
            # Due on the scheduled day itself. Compared with the start of the
            # period, not with today: cover that runs out part way through a
            # period must not bring a second charge inside that same period.
            until = covered_until.get(member.id)
            return until is None or until <= period_start

        return members, [m for m in members if is_due(m)]

    async def members_due(self, fee_type: FeeType, on: date) -> list[Member]:
        return (await self._split_due(fee_type, on))[1]

    @staticmethod
    def _require_schedulable(fee_type: FeeType, today: date) -> None:
        if fee_type.trigger_kind != "schedule":
            raise FeeChargingNotAllowed("This fee does not run on a schedule")
        if fee_type.applicable_to != "member":
            raise FeeChargingNotAllowed("Only member fees can be charged on a schedule")
        if not fee_type.is_active:
            raise FeeChargingNotAllowed("This fee is switched off. Make it active first")
        if fee_type.charging_starts_on is not None and fee_type.charging_starts_on <= today:
            raise FeeChargingNotAllowed("This fee is already being charged")

    async def preview(
        self, fee_type: FeeType, *, starts_on: date | None = None
    ) -> ChargingPreview:
        """What the first run would charge; by default on the next yearly date."""
        today = date.today()
        self._require_schedulable(fee_type, today)
        on = starts_on or self.next_scheduled_date(fee_type, today)
        if on < today:
            raise ValueError("The start date cannot be in the past")
        members, due = await self._split_due(fee_type, on)
        period_start, period_end = self.cycle(fee_type, on)
        # Periods follow the yearly date, not the start date, so whoever is
        # charged now is due again on the first day of the next period.
        next_charge_on = self.cycle(fee_type, period_end)[0]
        return ChargingPreview(
            first_charge_on=on,
            period_start=period_start,
            period_end=period_end,
            next_charge_on=next_charge_on,
            # With nobody due on the first date there is no first charge.
            next_charge_soon=bool(due) and next_charge_on - on <= _CHARGES_CLOSE_TOGETHER,
            active_members=len(members),
            members_to_charge=len(due),
            amount_each=fee_type.amount,
            total=fee_type.amount * len(due),
            currency=fee_type.currency,
        )

    async def confirm(self, fee_type: FeeType, *, starts_on: date) -> FeeType:
        """Let the daily job charge this fee from ``starts_on``.

        The date can still be moved until it arrives. The change is audited
        with the admin who made it (AuditableMixin).
        """
        if fee_type.charging_starts_on == starts_on and fee_type.is_active:
            return fee_type  # the same request again
        today = date.today()
        self._require_schedulable(fee_type, today)
        if starts_on < today:
            raise ValueError("The start date cannot be in the past")
        fee_type.charging_starts_on = starts_on
        await self._session.flush()
        _log.info(
            "fees.charging_confirmed", fee_type_code=fee_type.code, starts_on=str(starts_on)
        )
        return fee_type


class FeeAssessmentService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def assess(
        self,
        *,
        fee_type: FeeType,
        target_type: str,
        target_id: uuid.UUID,
        period_start: date,
        period_end: date | None,
        triggered_by_event_id: uuid.UUID | None,
        actor: uuid.UUID,
        idempotency_key: str,
    ) -> FeeAssessment:
        """Create a fee assessment. Idempotent via UNIQUE(fee_type_id, target_type, target_id, period_start).

        Posts assessment GL entry (Dr receivable, Cr income) in the same transaction.
        If fee_type.requires_collection=True, calls FeeCollectionService.auto_collect() inline.
        """
        # A penalty changes what its loan owes, in this same transaction.
        loan = None
        if target_type == "loan":
            loan = await LoanSnapshotService(self._session).lock(target_id)
            if loan is None:
                raise ValueError(f"Loan '{target_id}' not found")

        # Idempotency: return existing if already assessed for this period.
        existing = await self._session.scalar(
            select(FeeAssessment).where(
                FeeAssessment.fee_type_id == fee_type.id,
                FeeAssessment.target_type == target_type,
                FeeAssessment.target_id == target_id,
                FeeAssessment.period_start == period_start,
            )
        )
        if existing is not None:
            _log.info("fees.assess.idempotent_hit", fee_type_code=fee_type.code)
            return existing

        if loan is not None and loan.status not in ("disbursed", "in_arrears"):
            raise ValueError(
                f"Loan {loan.loan_reference} is {loan.status.replace('_', ' ')}. Only a loan "
                "that is being repaid can be charged a penalty."
            )

        # Resolve GL account IDs from codes.
        from app.modules.ledger.models import ChartOfAccount
        from app.modules.ledger.service import LedgerService

        income_account = await self._session.scalar(
            select(ChartOfAccount).where(ChartOfAccount.code == fee_type.gl_income_account_code)
        )
        if income_account is None:
            raise ValueError(
                f"GL income account '{fee_type.gl_income_account_code}' not found"
            )
        receivable_account = await self._session.scalar(
            select(ChartOfAccount).where(ChartOfAccount.code == fee_type.gl_receivable_account_code)
        )
        if receivable_account is None:
            raise ValueError(
                f"GL receivable account '{fee_type.gl_receivable_account_code}' not found"
            )

        if loan is not None and receivable_account.id in (
            loan.gl_principal_receivable_id, loan.gl_interest_receivable_id
        ):
            raise ValueError(
                f"The receivable account of '{fee_type.name}' also holds this loan's principal "
                "or interest. Use a separate account for penalties."
            )

        # Assessment GL entry: Dr receivable, Cr income.
        ledger_svc = LedgerService(self._session)
        entry = await ledger_svc.post_journal_entry(
            reference=f"FEE-ASSESS-{fee_type.code}-{target_id}",
            description=f"Fee assessment: {fee_type.name} ({period_start})",
            posted_by=actor,
            idempotency_key=f"fee-assess-{idempotency_key}",
            lines=[
                {
                    "account_id": receivable_account.id,
                    "debit_amount": fee_type.amount,
                    "credit_amount": Decimal("0"),
                    **loan_sub_ledger(target_type, target_id),
                },
                {
                    "account_id": income_account.id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": fee_type.amount,
                    **loan_sub_ledger(target_type, target_id),
                },
            ],
        )

        assessment = FeeAssessment(
            fee_type_id=fee_type.id,
            target_type=target_type,
            target_id=target_id,
            period_start=period_start,
            period_end=period_end,
            amount=fee_type.amount,
            currency=fee_type.currency,
            status="assessed",
            journal_entry_id=entry.id,
            triggered_by_event_id=triggered_by_event_id,
        )
        self._session.add(assessment)
        await self._session.flush()

        _log.info(
            "fees.assessed",
            fee_type_code=fee_type.code,
            target_type=target_type,
            target_id=str(target_id),
            amount=str(fee_type.amount),
        )

        # Auto-collect if configured.
        if fee_type.requires_collection:
            coll_svc = FeeCollectionService(self._session)
            await coll_svc.auto_collect(
                assessment=assessment,
                fee_type=fee_type,
                receivable_account_id=receivable_account.id,
                idempotency_key=idempotency_key,
            )
        if loan is not None:
            await LoanSnapshotService(self._session).refresh_penalties(loan.id)

        return assessment

    async def for_member(
        self, member_id: uuid.UUID
    ) -> list[tuple[FeeAssessment, str, str | None, Decimal]]:
        """A member's fees and the penalties on their loans, newest first:
        (record, fee name, loan reference, still owed)."""
        loans = await CreditQueryService(self._session).loan_references(member_id)
        paid = (
            select(func.coalesce(func.sum(FeeCollection.amount), Decimal("0")))
            .where(FeeCollection.fee_assessment_id == FeeAssessment.id)
            .scalar_subquery()
        )
        rows = await self._session.execute(
            select(FeeAssessment, FeeType.name, paid)
            .join(FeeType, FeeAssessment.fee_type_id == FeeType.id)
            .where(
                ((FeeAssessment.target_type == "member") & (FeeAssessment.target_id == member_id))
                | ((FeeAssessment.target_type == "loan") & FeeAssessment.target_id.in_(list(loans)))
            )
            .order_by(FeeAssessment.assessed_at.desc())
        )
        return [
            (
                fee,
                name,
                loans[fee.target_id] if fee.target_type == "loan" else None,
                fee.amount - collected
                if fee.status in ("assessed", "partially_paid")
                else Decimal("0"),
            )
            for fee, name, collected in rows
        ]

    async def get_assessment(self, assessment_id: uuid.UUID) -> FeeAssessment:
        a = await self._session.get(FeeAssessment, assessment_id)
        if a is None:
            raise ValueError(f"FeeAssessment '{assessment_id}' not found")
        return a

    async def list_assessments(
        self,
        *,
        status: str | None = None,
        target_type: str | None = None,
        target_id: uuid.UUID | None = None,
        fee_type_code: str | None = None,
    ) -> list[FeeAssessment]:
        q = select(FeeAssessment).order_by(FeeAssessment.assessed_at.desc())
        if status:
            q = q.where(FeeAssessment.status == status)
        if target_type:
            q = q.where(FeeAssessment.target_type == target_type)
        if target_id:
            q = q.where(FeeAssessment.target_id == target_id)
        if fee_type_code:
            q = q.join(FeeType).where(FeeType.code == fee_type_code)
        result = await self._session.execute(q)
        return list(result.scalars().all())


class FeeCollectionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_assessment(self, assessment_id: uuid.UUID) -> FeeAssessment | None:
        """Lock a fee; for a penalty its loan first, in the order a repayment uses."""
        loan_id = await self._session.scalar(
            select(FeeAssessment.target_id).where(
                FeeAssessment.id == assessment_id, FeeAssessment.target_type == "loan"
            )
        )
        if loan_id is not None:
            await LoanSnapshotService(self._session).lock(loan_id)
        row: FeeAssessment | None = await self._session.scalar(
            select(FeeAssessment)
            .where(FeeAssessment.id == assessment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return row

    async def _collected(self, assessment_id: uuid.UUID) -> Decimal:
        """Paid so far. Reversed payments count for nothing: their rows cancel out."""
        total = await self._session.scalar(
            select(func.coalesce(func.sum(FeeCollection.amount), Decimal("0"))).where(
                FeeCollection.fee_assessment_id == assessment_id
            )
        )
        return total or Decimal("0")

    async def update_status(self, assessment: FeeAssessment) -> None:
        """Set a fee's status from what has been paid, after a payment came or went."""
        collected = await self._collected(assessment.id)
        if collected >= assessment.amount:
            assessment.status = "paid"
            assessment.paid_at = datetime.now(UTC)
        else:
            assessment.status = "partially_paid" if collected > 0 else "assessed"
            assessment.paid_at = None
        await self._session.flush()

    async def _refresh_loan(self, assessment: FeeAssessment, *, reopen: bool = False) -> None:
        if assessment.target_type == "loan":
            await LoanSnapshotService(self._session).refresh_penalties(
                assessment.target_id, reopen=reopen
            )

    async def owed(self, assessment: FeeAssessment) -> Decimal:
        """Still to pay. Nothing once the fee is waived or cancelled."""
        if assessment.status not in ("assessed", "partially_paid"):
            return Decimal("0")
        return assessment.amount - await self._collected(assessment.id)

    async def _waiver_waiting(self, assessment_id: uuid.UUID) -> bool:
        from app.modules.maker_checker.service import ApprovalService

        waiting = await ApprovalService(self._session).find_pending(
            WAIVE_OPERATION, {"assessment_id": str(assessment_id)}
        )
        return waiting is not None

    async def auto_collect(
        self,
        *,
        assessment: FeeAssessment,
        fee_type: FeeType,
        receivable_account_id: uuid.UUID,
        idempotency_key: str,
    ) -> FeeCollection | None:
        """Attempt auto-collection from member's primary savings account.

        Callable only from FeeAssessmentService. Not an API route.
        Uses on_insufficient_funds='partial' — partial collection is a first-class outcome.
        """
        from app.modules.savings.service import SavingsService

        savings_svc = SavingsService(self._session)
        savings_account = await savings_svc.get_primary_account_for_member(assessment.target_id)

        if savings_account is None:
            _log.info(
                "fees.auto_collect.no_savings_account",
                assessment_id=str(assessment.id),
            )
            return None

        # Locked: somebody may be collecting or reversing the same fee right now.
        await self.lock_assessment(assessment.id)
        if assessment.status not in ("assessed", "partially_paid"):
            return None
        # Staff took a payment back, so staff decide how the fee is paid now. The daily
        # retry would otherwise take the same money again the next morning.
        if await self._session.scalar(
            select(FeeCollection.id)
            .where(FeeCollection.fee_assessment_id == assessment.id, FeeCollection.amount < 0)
            .limit(1)
        ):
            return None
        # Somebody asked to waive it: don't take the money while that is being decided.
        if await self._waiver_waiting(assessment.id):
            return None

        # A retry collects only what earlier collections left owing.
        collected = await self._collected(assessment.id)
        outstanding = assessment.amount - collected
        if outstanding <= Decimal("0"):
            return None

        result = await savings_svc.system_debit(
            savings_account_id=savings_account.id,
            amount=outstanding,
            reason="FEE_COLLECTION",
            source_module="fees",
            source_id=assessment.id,
            actor=_SYSTEM_ACTOR,
            idempotency_key=f"fee-collect-{idempotency_key}",
            contra_account_id=receivable_account_id,
            narration=f"Auto-collection: {fee_type.name}",
            on_insufficient_funds="partial",
        )

        if result.status == "zero":
            _log.info(
                "fees.auto_collect.zero_balance",
                assessment_id=str(assessment.id),
            )
            return None

        collection = FeeCollection(
            fee_assessment_id=assessment.id,
            amount=result.debited_amount,
            method="savings_deduction",
            collected_by=_SYSTEM_ACTOR,
            journal_entry_id=result.journal_entry_id,
            idempotency_key=f"fee-collect-{idempotency_key}",
            source_module="fees",
            source_id=assessment.id,
        )
        self._session.add(collection)

        if result.shortfall_amount == Decimal("0"):
            assessment.status = "paid"
            assessment.paid_at = datetime.now(UTC)
        else:
            assessment.status = "partially_paid"

        await self._session.flush()
        _log.info(
            "fees.collected",
            assessment_id=str(assessment.id),
            collected=str(result.debited_amount),
            shortfall=str(result.shortfall_amount),
        )
        return collection

    async def collect(
        self,
        *,
        assessment_id: uuid.UUID,
        amount: Decimal,
        method: str,
        collected_by: uuid.UUID,
        idempotency_key: str,
        contra_account_id: uuid.UUID,
    ) -> FeeCollection:
        """Manual collection (cash or journal_voucher). Called from API."""
        from app.modules.ledger.models import ChartOfAccount
        from app.modules.ledger.service import LedgerService

        existing = await self._session.scalar(
            select(FeeCollection).where(FeeCollection.idempotency_key == idempotency_key)
        )
        if existing is not None:
            debit = await LedgerService(self._session).get_debit_line(existing.journal_entry_id)
            ensure_same_request(
                (existing.fee_assessment_id, assessment_id),
                (existing.amount, amount),
                (existing.method, method),
                (debit.account_id, contra_account_id),
            )
            return existing

        # Locked, so two people collecting at once cannot both take the balance.
        assessment = await self.lock_assessment(assessment_id)
        if assessment is None:
            raise ValueError(f"FeeAssessment '{assessment_id}' not found")

        if assessment.status in ("paid", "waived", "cancelled"):
            raise ValueError(
                f"Assessment '{assessment_id}' has status '{assessment.status}' and cannot be collected"
            )

        already_collected = await self._collected(assessment_id)
        owed = assessment.amount - already_collected
        if amount > owed:
            raise ValueError(
                f"The collection of {amount:,.2f} is more than the {owed:,.2f} still owed on this fee"
            )

        # Resolve receivable account.
        ft = await self._session.get(FeeType, assessment.fee_type_id)
        if ft is None:
            raise ValueError(f"FeeType for assessment '{assessment_id}' not found")

        receivable_account = await self._session.scalar(
            select(ChartOfAccount).where(ChartOfAccount.code == ft.gl_receivable_account_code)
        )
        if receivable_account is None:
            raise ValueError(f"GL receivable account '{ft.gl_receivable_account_code}' not found")

        # Collection GL entry: Dr contra (cash), Cr receivable.
        ledger_svc = LedgerService(self._session)
        await ledger_svc.require_usable_account(
            contra_account_id,
            "cash_payment" if method == "cash" else "fee_journal_voucher",
        )
        entry = await ledger_svc.post_journal_entry(
            reference=f"FEE-COLL-{assessment_id}",
            description=f"Fee collection: {ft.name}",
            posted_by=collected_by,
            idempotency_key=f"fee-manual-collect-{idempotency_key}",
            lines=[
                {
                    "account_id": contra_account_id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                    **loan_sub_ledger(assessment.target_type, assessment.target_id),
                },
                {
                    "account_id": receivable_account.id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                    **loan_sub_ledger(assessment.target_type, assessment.target_id),
                },
            ],
        )

        collection = FeeCollection(
            fee_assessment_id=assessment_id,
            amount=amount,
            method=method,
            collected_by=collected_by,
            journal_entry_id=entry.id,
            idempotency_key=idempotency_key,
            source_module="fees",
            source_id=assessment_id,
        )
        self._session.add(collection)

        await self._session.flush()
        await self.update_status(assessment)
        await self._refresh_loan(assessment)
        return collection

    # ── Reversal ──────────────────────────────────────────────────────────────

    async def check_reversal(self, transaction_id: uuid.UUID) -> Reversible:
        """Lock the fee, then return the payment if it can be reversed."""
        from app.modules.ledger.service import LedgerService

        collection = await self._session.get(FeeCollection, transaction_id)
        if collection is None:
            raise NothingToReverse
        assessment = await self.lock_assessment(collection.fee_assessment_id)
        assert assessment is not None  # noqa: S101 — foreign key
        await LedgerService(self._session).require_not_reversed(collection.journal_entry_id)
        if collection.method == "loan_repayment":
            raise CannotReverse(
                "This penalty was paid with a loan repayment. Reverse the repayment on the loan."
            )
        if assessment.status not in ("partially_paid", "paid"):
            raise CannotReverse(
                f"This fee is {assessment.status}, so its payments can't be reversed."
            )
        member_id = assessment.target_id if assessment.target_type == "member" else None
        if assessment.target_type == "loan":
            borrower = await CreditQueryService(self._session).borrower_of(assessment.target_id)
            member_id = borrower[0] if borrower else None
        return Reversible(
            transaction_id=collection.id,
            journal_entry_id=collection.journal_entry_id,
            member_id=member_id,
            amount=collection.amount,
            label="Fee payment",
            posted_at=collection.collected_at,
        )

    async def reverse(
        self, transaction_id: uuid.UUID, *, reason: str, posted_by: uuid.UUID
    ) -> Reversal:
        """Take back a fee payment; the fee is owed again. Only from an approved reversal.

        A payment that came out of the member's savings goes back there.
        """
        from app.modules.ledger.service import LedgerService
        from app.modules.savings.service import SavingsService

        subject = await self.check_reversal(transaction_id)
        original = await self._session.get_one(FeeCollection, transaction_id)
        entry = await LedgerService(self._session).reverse_journal_entry(
            original.journal_entry_id, reason=reason, posted_by=posted_by
        )
        if original.method == "savings_deduction":
            await SavingsService(self._session).record_reversal(
                original_entry_id=subject.journal_entry_id,
                reversal_entry_id=entry.id,
                posted_by=posted_by,
            )
        row = FeeCollection(
            fee_assessment_id=original.fee_assessment_id,
            amount=-original.amount,
            method=original.method,
            collected_by=posted_by,
            journal_entry_id=entry.id,
            idempotency_key=f"reversal-{original.id}",
            source_module=original.source_module,
            source_id=original.source_id,
        )
        self._session.add(row)
        await self._session.flush()

        assessment = await self._session.get_one(FeeAssessment, original.fee_assessment_id)
        await self.update_status(assessment)
        await self._refresh_loan(assessment, reopen=True)
        _log.info("fees.collection_reversed", collection_id=str(original.id))
        return Reversal(transaction_id=row.id, journal_entry_id=entry.id)

    async def list_collections(self, assessment_id: uuid.UUID) -> list[FeeCollection]:
        result = await self._session.execute(
            select(FeeCollection)
            .where(FeeCollection.fee_assessment_id == assessment_id)
            .order_by(FeeCollection.collected_at)
        )
        return list(result.scalars().all())
