"""A flat loan owes its whole interest from payout and pays it installment by installment.

Worked by hand: 100,000 at 12% a year over 12 months.
    interest     100,000 x 12% x 12/12 = 12,000
    installment  8,333.3333 principal + 1,000 interest = 9,333.3333
    last one     100,000 - 11 x 8,333.3333 = 8,333.3337 principal + 1,000 interest
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text

from app.modules.credit.beat import _accrue_for_tenant, _mark_arrears_for_tenant
from app.modules.credit.models import Loan, LoanInstallment, LoanRepayment, PayrollBatchLine
from app.modules.credit.services._schedule import split_evenly
from app.modules.credit.services.payroll import PayrollBatchService
from app.modules.credit.services.restructuring import LoanRestructuringService
from app.modules.credit.services.statement import LoanStatementService
from app.modules.credit.services.write_off import LoanWriteOffService
from app.modules.ledger.models import JournalEntry
from app.modules.maker_checker.service import ApprovalService
from app.modules.reporting.models import ReportLoanPortfolioRow
from app.modules.reporting.services.loan_portfolio import LoanPortfolioService
from scripts import check_loan_interest
from tests.modules.credit.test_guarantor_enforcement import CHECKER, STAFF
from tests.modules.credit.test_service import TEST_TENANT_SCHEMA
from tests.modules.reversals.scene import Books, books  # noqa: F401

D = Decimal
INSTALLMENT = D("9333.3333")


async def _flat(books: Books, *guarantors: uuid.UUID, **more: Any) -> Loan:  # noqa: F811
    return await books.loan(*guarantors, interest="flat", **more)


async def _now(books: Books, loan: Loan) -> Loan:  # noqa: F811
    return await books.run(lambda s: s.get(Loan, loan.id))


async def _schedule(books: Books, loan: Loan) -> list[LoanInstallment]:  # noqa: F811
    return await books.all(
        select(LoanInstallment)
        .where(LoanInstallment.loan_id == loan.id, LoanInstallment.is_superseded.is_(False))
        .order_by(LoanInstallment.period_number)
    )


async def _assert_schedule_is_what_is_owed(books: Books, loan: Loan) -> None:  # noqa: F811
    now, rows = await _now(books, loan), await _schedule(books, loan)
    assert sum(i.interest_due - i.interest_paid for i in rows) == now.accrued_interest
    assert sum(i.principal_due - i.principal_paid for i in rows) == now.outstanding_principal
    assert all(i.total_due == i.principal_due + i.interest_due for i in rows)
    await books.assert_books_agree()


async def _change_terms(books: Books, loan: Loan, kind: str, periods: int) -> None:  # noqa: F811
    await books.run(lambda s: LoanRestructuringService(s)._execute_restructuring(
        loan_id=loan.id, restructuring_type=kind, periods_added=periods, reason="x",
        actor_id=STAFF, idempotency_key=str(uuid.uuid4()), approval_request_id=None,
    ))


async def test_twelve_installments_pay_it_off_to_the_last_cent(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "100000")
    loan = await _flat(books, ann)
    start = await _now(books, loan)
    assert (start.outstanding_principal, start.accrued_interest) == (100000, 12000)
    rows = await _schedule(books, loan)
    assert [i.interest_due for i in rows] == [1000] * 12
    assert [i.principal_due for i in rows] == [D("8333.3333")] * 11 + [D("8333.3337")]
    await _assert_schedule_is_what_is_owed(books, loan)

    for number in range(1, 12):
        await books.repay(loan, INSTALLMENT)
        now, rows = await _now(books, loan), await _schedule(books, loan)
        assert now.accrued_interest == 12000 - 1000 * number
        assert now.outstanding_principal == 100000 - D("8333.3333") * number
        assert [i.status for i in rows] == ["paid"] * number + ["pending"] * (12 - number)
        assert now.status == "disbursed"
    await _assert_schedule_is_what_is_owed(books, loan)
    assert await books.free(ann) > 0

    # The principal alone no longer closes it.
    await books.repay(loan, "8333.3337")
    now = await _now(books, loan)
    assert (now.status, now.accrued_interest, now.outstanding_principal) == ("disbursed", 0, 1000)
    await books.repay(loan, "1000")
    now = await _now(books, loan)
    assert (now.status, now.total_paid_principal, now.total_paid_interest) == (
        "closed", 100000, 12000)
    assert await books.free(ann) == 100000
    await _assert_schedule_is_what_is_owed(books, loan)


async def test_part_payments_take_each_installment_interest_first(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    for amount, interest, principal in (
        ("600", 600, 0),
        ("600", 400, 200),
        ("9133.3333", 1000, D("8133.3333")),  # the rest of the first, the interest of the second
        ("20000", 2000, 18000),
    ):
        row = await books.repay(loan, amount)
        paid = await books.run(lambda s, row=row: s.get(LoanRepayment, row))
        assert (paid.interest_applied, paid.principal_applied) == (interest, principal), amount
        await _assert_schedule_is_what_is_owed(books, loan)


async def test_a_borrower_who_pays_on_time_is_never_in_arrears(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT * 2)
    await books.overdue_since(loan, periods=2)
    await _mark_arrears_for_tenant(TEST_TENANT_SCHEMA, books.engine)
    assert (await _now(books, loan)).status == "disbursed"
    await books.overdue_since(loan, periods=3)
    await _mark_arrears_for_tenant(TEST_TENANT_SCHEMA, books.engine)
    assert (await _now(books, loan)).status == "in_arrears"


async def test_early_payoff_takes_all_the_interest_and_no_more(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT)
    owed = D("112000") - INSTALLMENT
    with pytest.raises(ValueError, match=r"more than the 102,666\.67 owed"):
        await books.repay(loan, owed + D("0.01"))
    payoff = await books.repay(loan, owed)
    now = await _now(books, loan)
    assert (now.status, now.total_paid_interest) == ("closed", 12000)
    assert {i.status for i in await _schedule(books, loan)} == {"paid"}
    await _assert_schedule_is_what_is_owed(books, loan)

    # Taking it back reopens the loan with the interest still owed.
    await books.reverse("loan_repayment", payoff)
    now = await _now(books, loan)
    assert (now.status, now.accrued_interest) == ("disbursed", 11000)
    await _assert_schedule_is_what_is_owed(books, loan)


async def test_reversals_walk_back_to_payout_with_guarantors(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "100000")
    loan = await _flat(books, ann)
    states, payments = [], []
    for amount in ("500", "9333.3333", "13000.01", "40000", None):
        states.append(await books.loan_state(loan))
        payments.append(await books.repay(loan, amount or await books.owed(loan)))
    assert (await _now(books, loan)).status == "closed"
    while payments:
        await books.reverse("loan_repayment", payments.pop())
        assert await books.loan_state(loan) == states.pop()
        await _assert_schedule_is_what_is_owed(books, loan)
    assert await books.free(ann) == 0


async def test_payroll_deductions_collect_the_interest(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    loan = await _flat(books, borrower=ann)

    async def batch(s: Any) -> None:
        made = await PayrollBatchService(s).submit_batch(
            rows=[{"member_id": str(ann), "amount": str(INSTALLMENT)}], source_format="json",
            actor_id=STAFF, idempotency_key=f"pb-{uuid.uuid4()}",
            clearing_account_id=books.accounts["payroll_clearing_id"],
        )
        await s.commit()
        await ApprovalService(s).approve(request_id=made.approval_request_id, actor_user_id=CHECKER)

    await books.run(batch)
    (line,) = await books.all(select(PayrollBatchLine).where(PayrollBatchLine.member_id == ann))
    assert (line.status, line.error_reason) == ("applied", None)
    now = await _now(books, loan)
    assert (now.total_paid_interest, now.total_paid_principal) == (1000, D("8333.3333"))
    await _assert_schedule_is_what_is_owed(books, loan)


async def _write_off(books: Books, loan: Loan, amount: str) -> None:  # noqa: F811
    async def step(s: Any) -> None:
        await LoanWriteOffService(s)._execute_write_off(
            loan=await s.get(Loan, loan.id), amount=D(amount), reason="x", actor_id=STAFF,
            idem_key=str(uuid.uuid4()), loan_loss_account_code="5100",
        )

    await books.run(step)


async def test_a_part_written_off_loan_closes_after_the_rest_and_all_interest(
    books: Books,  # noqa: F811
) -> None:
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT)
    await _write_off(books, loan, "50000")
    await books.assert_books_agree()
    now = await _now(books, loan)
    assert now.accrued_interest == 11000
    await books.repay(loan, now.outstanding_principal)  # leaves an amount equal to the interest
    assert (await _now(books, loan)).status == "disbursed"
    await books.repay(loan, "11000")
    now = await _now(books, loan)
    assert (now.status, now.total_paid_interest) == ("closed", 12000)
    await books.assert_books_agree()


async def test_a_full_write_off_leaves_the_interest_on_the_loan_as_in_the_ledger(
    books: Books,  # noqa: F811
) -> None:
    loan = await _flat(books)
    await _write_off(books, loan, "100000")
    now = await _now(books, loan)
    assert (now.status, now.accrued_interest) == ("written_off", 12000)
    await books.assert_books_agree()


async def test_more_time_spreads_the_interest_owed_without_adding_any(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT + 500)  # one installment and half the next one's interest
    entries = len(await books.all(select(JournalEntry.id)))
    await _change_terms(books, loan, "term_extension", 4)
    assert len(await books.all(select(JournalEntry.id))) == entries
    rows = await _schedule(books, loan)
    assert [i.interest_due for i in rows] == [1000] + [D("700")] * 15  # 10,500 over 15
    await _assert_schedule_is_what_is_owed(books, loan)

    before = await books.loan_state(loan)
    payment = await books.repay(loan, "7000")
    await books.reverse("loan_repayment", payment)
    assert await books.loan_state(loan) == before
    await books.repay(loan, await books.owed(loan))
    now = await _now(books, loan)
    assert (now.status, now.total_paid_interest) == ("closed", 12000)
    assert {i.status for i in await _schedule(books, loan)} == {"paid"}


async def test_a_payment_holiday_keeps_what_was_already_paid(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT + 1500)
    await _change_terms(books, loan, "payment_holiday", 2)
    rows = await _schedule(books, loan)
    assert (rows[1].interest_due, rows[1].principal_due) == (0, D("7833.3333"))
    await _assert_schedule_is_what_is_owed(books, loan)
    await books.repay(loan, await books.owed(loan))
    assert (await _now(books, loan)).total_paid_interest == 12000
    assert {i.status for i in await _schedule(books, loan)} == {"paid"}


async def test_statement_and_portfolio_show_the_interest(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.repay(loan, INSTALLMENT)
    lines = await books.run(lambda s: LoanStatementService(s).get_statement(loan_id=loan.id))
    assert lines[-1].running_balance == await books.owed(loan) == 112000 - INSTALLMENT

    async def portfolio(s: Any) -> Any:
        await LoanPortfolioService(s).materialize(as_of_date=date.today())
        row = await s.scalar(
            select(ReportLoanPortfolioRow).where(ReportLoanPortfolioRow.loan_id == loan.id))
        found = row.accrued_interest
        await s.execute(text("DELETE FROM report_loan_portfolio_rows"))
        await s.execute(text("DELETE FROM report_runs"))
        return found

    assert await books.run(portfolio) == 11000


async def test_the_daily_accrual_adds_nothing_to_a_flat_loan(books: Books) -> None:  # noqa: F811
    loan = await _flat(books)
    await books.overdue_since(loan, periods=3)
    await _accrue_for_tenant(TEST_TENANT_SCHEMA, books.engine)
    assert (await _now(books, loan)).accrued_interest == 12000
    await books.assert_books_agree()


async def test_reducing_balance_still_takes_all_accrued_interest_first(books: Books) -> None:  # noqa: F811
    loan = await books.loan()
    assert (await _now(books, loan)).accrued_interest == 0
    await books.accrue(loan, 1)
    await books.accrue(loan, 2)
    interest = (await _now(books, loan)).accrued_interest
    row = await books.repay(loan, "5000")
    found = await books.run(lambda s: s.get(LoanRepayment, row))
    assert (found.interest_applied, found.principal_applied) == (interest, 5000 - interest)
    await books.assert_books_agree()


def test_split_evenly_adds_up() -> None:
    assert split_evenly(D("0"), 3) == [0, 0, 0]
    assert split_evenly(D("10"), 3) == [D("3.3333"), D("3.3333"), D("3.3334")]
    assert split_evenly(D("10"), 1) == [10]


async def test_the_check_script_finds_loans_paid_out_before_the_fix(books: Books) -> None:  # noqa: F811
    good, old = await _flat(books), await _flat(books)
    await books.repay(good, INSTALLMENT)
    await books.run(lambda s: s.execute(
        text("UPDATE loans SET accrued_interest = 0 WHERE id = :id"), {"id": old.id}))

    async def missing(s: Any) -> dict[str, Decimal]:
        rows = (await s.execute(text(check_loan_interest.QUERY))).mappings()
        return {r["loan_reference"]: r["missing"] for r in rows}

    assert await books.run(missing) == {good.loan_reference: 0, old.loan_reference: 12000}
