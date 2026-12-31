"""A SACCO with every kind of payment, and the checks that its books still agree."""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest_asyncio
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

import app.modules.credit.executors  # noqa: F401
import app.modules.fees.executors  # noqa: F401
import app.modules.reversals.executors  # noqa: F401
import app.modules.shares.executors  # noqa: F401
from app.modules.credit.models import (
    Loan,
    LoanGuarantor,
    LoanGuarantorLien,
    LoanInstallment,
    LoanProduct,
    LoanRepayment,
)
from app.modules.credit.services.repayment import LoanRepaymentService
from app.modules.credit.services.snapshot import LoanSnapshotService
from app.modules.credit.services.statement import LoanStatementService
from app.modules.fees.models import FeeAssessment, FeeCollection, FeeType
from app.modules.fees.penalties import LoanPenaltyService
from app.modules.fees.service import FeeAssessmentService, FeeCollectionService
from app.modules.ledger.models import ChartOfAccount, JournalEntry, JournalLine
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.service import ApprovalService
from app.modules.reversals.service import ReversalService
from app.modules.savings.models import SavingsAccount, SavingsTransaction
from app.modules.savings.service import SavingsService
from app.modules.shares.models import MemberShareAccount, ShareProduct, ShareTransaction
from app.modules.shares.service import ShareService
from tests.ledger_lock import allow_ledger_cleanup
from tests.modules.credit.test_guarantor_enforcement import CHECKER, STAFF, Scene
from tests.modules.credit.test_service import (
    _cleanup,
    _new_session,
    _setup_disbursement_accounts,
)

ZERO = Decimal("0")


class Books(Scene):
    async def all(self, statement: Any) -> list[Any]:
        async def step(s: Any) -> list[Any]:
            return list((await s.scalars(statement)).all())

        return await self.run(step)

    async def rows(self, sql: str) -> list[Any]:
        async def step(s: Any) -> list[Any]:
            return list((await s.execute(text(sql))).all())

        return await self.run(step)

    # ── Payments ─────────────────────────────────────────────────────────────

    async def paid_in(self, member: uuid.UUID, amount: str) -> uuid.UUID:
        await self.deposit(member, amount)
        return await self._newest(member, "deposit")

    async def paid_out(self, member: uuid.UUID, amount: str) -> uuid.UUID:
        await self.withdraw(member, amount)
        return await self._newest(member, "withdrawal")

    async def _newest(self, member: uuid.UUID, kind: str) -> uuid.UUID:
        account = await self.account_of(member)
        found = await self.all(
            select(SavingsTransaction.id)
            .where(
                SavingsTransaction.savings_account_id == account,
                SavingsTransaction.transaction_type == kind,
            )
            .order_by(SavingsTransaction.posted_at.desc())
            .limit(1)
        )
        return found[0]

    async def shares(self, member: uuid.UUID, quantity: int) -> tuple[uuid.UUID, uuid.UUID]:
        """(share account, purchase)."""

        async def step(s: Any) -> tuple[uuid.UUID, uuid.UUID]:
            product = await s.scalar(select(ShareProduct))
            if product is None:
                product = ShareProduct(
                    name="Ordinary", par_value=Decimal("1000"), minimum_shares=1,
                    share_capital_account_id=self.accounts["share_capital_id"],
                )
                s.add(product)
                await s.flush()
            account = await s.scalar(
                select(MemberShareAccount).where(MemberShareAccount.member_id == member)
            )
            svc = ShareService(s)
            if account is None:
                account = await svc.open_account(member_id=member, share_product_id=product.id)
            txn = await svc.purchase_shares(
                share_account_id=account.id, quantity=quantity,
                payment_account_id=self.accounts["cash_account_id"], posted_by=STAFF,
                idempotency_key=f"sh-{uuid.uuid4()}",
            )
            return account.id, txn.id

        return await self.run(step)

    async def redeem(self, account: uuid.UUID, quantity: int) -> None:
        async def step(s: Any) -> None:
            request = await ShareService(s).submit_redemption(
                share_account_id=account, quantity=quantity,
                payment_account_id=self.accounts["cash_account_id"], submitted_by=STAFF,
                idempotency_key=f"rd-{uuid.uuid4()}",
            )
            done = await ApprovalService(s).approve(request_id=request, actor_user_id=CHECKER)
            assert done.status == "executed", done.execution_result

        await self.run(step)

    async def fee(self, member: uuid.UUID, amount: str, *, from_savings: bool = False) -> uuid.UUID:
        """A charged fee. ``from_savings`` lets it be collected at once."""

        async def step(s: Any) -> uuid.UUID:
            code = f"FEE_{uuid.uuid4().hex[:6]}"
            fee_type = FeeType(
                code=code, name=code, applicable_to="member", amount_kind="fixed",
                amount=Decimal(amount), currency="UGX", trigger_kind="manual",
                requires_collection=from_savings, gl_income_account_code="4200",
                gl_receivable_account_code="1400",
            )
            s.add(fee_type)
            await s.flush()
            made = await FeeAssessmentService(s).assess(
                fee_type=fee_type, target_type="member", target_id=member,
                period_start=date.today(), period_end=None, triggered_by_event_id=None,
                actor=STAFF, idempotency_key=code,
            )
            return made.id

        return await self.run(step)

    async def penalty(self, loan: Loan, amount: str) -> uuid.UUID:
        """A penalty charged on a loan, as staff do under Fees."""

        async def step(s: Any) -> uuid.UUID:
            code = f"PEN_{uuid.uuid4().hex[:6]}"
            fee_type = FeeType(
                code=code, name="Late payment", applicable_to="loan", amount_kind="fixed",
                amount=Decimal(amount), currency="UGX", trigger_kind="manual",
                requires_collection=False, gl_income_account_code="4200",
                gl_receivable_account_code="1400",
            )
            s.add(fee_type)
            await s.flush()
            made = await FeeAssessmentService(s).assess(
                fee_type=fee_type, target_type="loan", target_id=loan.id,
                period_start=date.today(), period_end=None, triggered_by_event_id=None,
                actor=STAFF, idempotency_key=code,
            )
            return made.id

        return await self.run(step)

    async def collect(self, fee: uuid.UUID, amount: str) -> uuid.UUID:
        async def step(s: Any) -> uuid.UUID:
            row = await FeeCollectionService(s).collect(
                assessment_id=fee, amount=Decimal(amount), method="cash", collected_by=STAFF,
                idempotency_key=f"fc-{uuid.uuid4()}",
                contra_account_id=self.accounts["cash_account_id"],
            )
            return row.id

        return await self.run(step)

    async def collections(self, fee: uuid.UUID) -> list[FeeCollection]:
        return await self.run(lambda s: FeeCollectionService(s).list_collections(fee))

    async def loan(
        self, *guarantors: uuid.UUID, amount: str = "100000", borrower: uuid.UUID | None = None,
        interest: str = "reducing_balance",
    ) -> Loan:
        app = await self.application(len(guarantors), amount, borrower)
        await self.run(lambda s: s.execute(
            update(LoanProduct).values(interest_method=interest)))
        if guarantors:
            await self.accepted(app, *guarantors)
        await self.approve(app)
        return await self.pay_out(app)

    async def repay(
        self, loan: Loan, amount: str | Decimal, *, savings: uuid.UUID | None = None, **more: Any
    ) -> uuid.UUID:
        async def step(s: Any) -> uuid.UUID:
            row = await LoanRepaymentService(s).apply_repayment(
                loan_id=loan.id, amount=Decimal(amount), posted_by=STAFF,
                payment_account_id=self.accounts[
                    "savings_liability_id" if savings else "cash_account_id"
                ],
                savings_account_id=savings, idempotency_key=f"rp-{uuid.uuid4()}", **more,
            )
            return row.id

        return await self.run(step)

    async def owed(self, loan: Loan) -> Decimal:
        row = await self.run(lambda s: s.get(Loan, loan.id))
        return row.outstanding_principal + row.accrued_interest + row.accrued_penalties

    async def overdue_since(self, loan: Loan, periods: int) -> None:
        """Move the schedule back so that ``periods`` instalments are already due."""

        async def step(s: Any) -> None:
            for inst in await s.scalars(
                select(LoanInstallment).where(LoanInstallment.loan_id == loan.id)
            ):
                inst.due_date = date.today() + timedelta(days=30 * (inst.period_number - periods) - 1)

        await self.run(step)

    async def accrue(self, loan: Loan, period: int) -> None:
        async def step(s: Any) -> None:
            inst = await s.scalar(
                select(LoanInstallment).where(
                    LoanInstallment.loan_id == loan.id,
                    LoanInstallment.period_number == period,
                    LoanInstallment.is_superseded.is_(False),
                )
            )
            await LoanSnapshotService(s).accrue_interest(
                loan=await s.get(Loan, loan.id), installment=inst, amount=inst.interest_due,
                posted_by=STAFF, idempotency_key=f"ac-{uuid.uuid4()}",
            )

        await self.run(step)

    # ── Reversing ────────────────────────────────────────────────────────────

    def ask(self, kind: str, transaction: uuid.UUID, key: str | None = None, **more: Any) -> Any:
        """A step asking for a reversal; returns the request's id."""

        async def step(s: Any) -> uuid.UUID:
            request = await ReversalService(s).request(
                **{
                    "kind": kind, "transaction_id": transaction, "reason": "Entered twice",
                    "requested_by": STAFF, "idempotency_key": key or f"rv-{uuid.uuid4()}", **more,
                }
            )
            return request.id

        return step

    @staticmethod
    def agree(request: uuid.UUID, who: uuid.UUID = CHECKER) -> Any:
        async def step(s: Any) -> Any:
            done = await ApprovalService(s).approve(request_id=request, actor_user_id=who)
            return done.status, done.execution_result

        return step

    async def reverse(self, kind: str, transaction: uuid.UUID) -> uuid.UUID:
        """Ask and approve; returns the id of the opposite row."""
        request = await self.run(self.ask(kind, transaction))
        status, result = await self.run(self.agree(request))
        assert status == "executed", result
        return uuid.UUID(result["reversal_id"])

    async def loan_state(self, loan: Loan) -> dict[str, Any]:
        """Everything a repayment may change, and nothing else."""

        async def step(s: Any) -> dict[str, Any]:
            def pick(row: Any, *names: str) -> tuple[Any, ...]:
                return tuple(getattr(row, n) for n in names)

            row = await s.get(Loan, loan.id)
            liens = await s.execute(
                select(LoanGuarantorLien, LoanGuarantor)
                .join(LoanGuarantor, LoanGuarantor.id == LoanGuarantorLien.loan_guarantor_id)
                .where(LoanGuarantor.loan_id == loan.id)
                .order_by(LoanGuarantorLien.id)
            )
            schedule = await s.scalars(
                select(LoanInstallment)
                .where(LoanInstallment.loan_id == loan.id)
                .order_by(LoanInstallment.is_superseded, LoanInstallment.period_number)
            )
            return {
                "loan": pick(
                    row, "outstanding_principal", "accrued_interest", "accrued_penalties",
                    "total_paid_principal", "total_paid_interest", "total_paid_penalties",
                    "status", "closed_at", "last_repayment_amount",
                ),
                "schedule": [
                    pick(i, "period_number", "principal_paid", "interest_paid", "status", "paid_at")
                    for i in schedule
                ],
                "holds": [
                    (*pick(lien, "current_lien", "is_active"), *pick(g, "status", "released_at"))
                    for lien, g in liens
                ],
            }

        return await self.run(step)

    async def assert_books_agree(self) -> None:
        """Every member balance equals its ledger account."""

        async def step(s: Any) -> None:
            ledger = LedgerService(s)

            async def total(statement: Any) -> Decimal:
                return Decimal(await s.scalar(statement) or 0)

            a = self.accounts
            savings = [
                await SavingsService(s).get_balance(i)
                for i in await s.scalars(select(SavingsAccount.id))
            ]
            shares = [
                (await ShareService(s).get_balance(i))[1]
                for i in await s.scalars(select(MemberShareAccount.id))
            ]
            assert min(savings, default=ZERO) >= 0
            expected = {
                "savings_liability_id": sum(savings, ZERO),
                "share_capital_id": sum(shares, ZERO),
                "fee_receivable_id": await total(select(func.sum(FeeAssessment.amount)))
                - await total(select(func.sum(FeeCollection.amount)))
                - await total(select(func.sum(FeeAssessment.waived_amount))),
                "principal_recv_id": await total(select(func.sum(Loan.outstanding_principal))),
                "interest_recv_id": await total(select(func.sum(Loan.accrued_interest))),
            }
            found = {k: await ledger.get_account_balance(a[k]) for k in expected}
            assert found == expected
            unbalanced = await s.scalars(
                select(JournalLine.journal_entry_id)
                .group_by(JournalLine.journal_entry_id)
                .having(func.sum(JournalLine.debit_amount) != func.sum(JournalLine.credit_amount))
            )
            assert unbalanced.all() == []
            # The rows of a loan add up to what the loan says was paid.
            for loan in await s.scalars(select(Loan)):
                paid = await total(
                    select(func.sum(LoanRepayment.amount)).where(LoanRepayment.loan_id == loan.id)
                )
                assert paid == (
                    loan.total_paid_principal + loan.total_paid_interest + loan.total_paid_penalties
                    - await total(
                        # Penalties paid on the Fees page have no repayment row.
                        select(func.sum(FeeCollection.amount))
                        .join(FeeAssessment, FeeCollection.fee_assessment_id == FeeAssessment.id)
                        .where(
                            FeeAssessment.target_id == loan.id,
                            FeeCollection.method != "loan_repayment",
                        )
                    )
                )
                # Its penalties: the loan, the fee records and the ledger say the same.
                owed = await total(
                    select(func.sum(JournalLine.debit_amount - JournalLine.credit_amount)).where(
                        JournalLine.account_id == a["fee_receivable_id"],
                        JournalLine.sub_ledger_id == loan.id,
                    )
                )
                assert loan.accrued_penalties == owed
                assert (loan.accrued_penalties, loan.total_paid_penalties) == (
                    await LoanPenaltyService(s).totals(loan.id)
                )
                statement = await LoanStatementService(s).get_statement(loan_id=loan.id)
                assert statement[-1].running_balance == (
                    loan.outstanding_principal + loan.accrued_interest + owed
                )

        await self.run(step)

    async def originals(self) -> set[Any]:
        """Everything recorded so far, to prove it is never touched."""
        out: set[Any] = set()
        for table in (
            "journal_entries", "journal_lines", "savings_transactions", "share_transactions",
            "loan_repayments", "fee_collections",
        ):
            out |= {(table, r[0]) for r in await self.rows(f"SELECT t::text FROM {table} t")}  # noqa: S608
        return out


async def _clean(engine: AsyncEngine) -> None:
    session = await _new_session(engine)
    try:
        await allow_ledger_cleanup(session)
        for model in (
            FeeCollection, FeeAssessment, FeeType, ShareTransaction, MemberShareAccount, ShareProduct,
        ):
            await session.execute(delete(model))
        for table in (
            "approval_actions", "approval_requests", "approval_settings", "notification_events",
            "report_savings_statement_lines", "report_runs",
        ):
            await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await session.commit()
    finally:
        await session.close()
    await _cleanup(engine)


@pytest_asyncio.fixture
async def books(test_engine: AsyncEngine) -> AsyncIterator[Books]:
    await _clean(test_engine)
    accounts = await _setup_disbursement_accounts(test_engine)
    out = Books(test_engine, accounts)

    async def more(s: Any) -> None:
        for key, code, name, kind in (
            ("share_capital_id", "3010", "Share Capital", "equity"),
            ("fee_receivable_id", "1400", "Fees Receivable", "asset"),
            ("fee_income_id", "4200", "Fee Income", "income"),
            ("payroll_clearing_id", "1500", "Payroll Clearing", "asset"),
        ):
            account = ChartOfAccount(
                code=code, name=name, account_type=kind,
                purpose="payroll_clearing" if code == "1500" else None,
            )
            s.add(account)
            await s.flush()
            accounts[key] = account.id

    try:
        await out.run(more)
        yield out
    finally:
        await _clean(test_engine)


async def count_entries(books: Books) -> int:
    return len(await books.all(select(JournalEntry.id)))
