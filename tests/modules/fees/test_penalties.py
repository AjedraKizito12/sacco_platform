"""Penalties on a loan: charged, owed, paid, taken back, and never counted twice."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text, update

from app.core.audit.models import TenantAuditLog
from app.modules.credit.beat import _reconcile_for_tenant
from app.modules.credit.models import Loan, LoanRepayment, PayrollBatchLine
from app.modules.credit.services.payroll import PayrollBatchService
from app.modules.credit.services.restructuring import LoanRestructuringService
from app.modules.credit.services.write_off import LoanWriteOffService
from app.modules.fees.models import FeeAssessment, FeeType
from app.modules.fees.service import FeeAssessmentService
from app.modules.ledger.models import JournalLine
from app.modules.ledger.reversible import CannotReverse
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.models import Member
from app.modules.reporting.services.loan_portfolio import LoanPortfolioService
from app.modules.reporting.services.member_statement import MemberStatementService
from tests.conftest import TEST_TENANT_SCHEMA
from tests.modules.credit.test_guarantor_enforcement import CHECKER, STAFF
from tests.modules.fees.test_waivers import ask, waive
from tests.modules.reversals.scene import Books, books, count_entries  # noqa: F401
from tests.security.conftest import member_headers
from tests.security.staff_roles import sacco

D = Decimal


async def fresh(books: Books, loan: Loan) -> Loan:  # noqa: F811
    return await books.run(lambda s: s.get(Loan, loan.id))


async def fee_row(books: Books, fee: uuid.UUID) -> FeeAssessment:  # noqa: F811
    return await books.run(lambda s: s.get(FeeAssessment, fee))


async def figures(books: Books, loan: Loan) -> tuple[Any, ...]:  # noqa: F811
    """(status, principal, penalties owed, penalties paid), once the books agree."""
    await books.assert_books_agree()
    row = await fresh(books, loan)
    return row.status, row.outstanding_principal, row.accrued_penalties, row.total_paid_penalties


async def write_off(books: Books, loan: Loan, amount: str) -> None:  # noqa: F811
    async def step(s: Any) -> None:
        await LoanWriteOffService(s)._execute_write_off(
            loan=await s.get(Loan, loan.id), amount=D(amount), reason="x", actor_id=STAFF,
            idem_key=str(uuid.uuid4()), loan_loss_account_code="5100")

    await books.run(step)


async def test_a_charge_shows_on_the_loan_and_a_repayment_clears_it(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000", interest="flat")
    first, second = await books.penalty(loan, "500"), await books.penalty(loan, "300")
    assert await figures(books, loan) == ("disbursed", 12000, 800, 0)

    # Interest and principal come first, so a normal instalment leaves penalties alone.
    await books.repay(loan, "2000")
    assert (await figures(books, loan))[2:] == (800, 0)

    # Everything but 250: the older penalty is settled, the newer one in part.
    await books.repay(loan, await books.owed(loan) - 250)
    assert await figures(books, loan) == ("disbursed", 0, 250, 550)
    assert [(await fee_row(books, f)).status for f in (first, second)] == ["paid", "partially_paid"]
    assert [(c.method, c.amount) for c in await books.collections(second)] == [
        ("loan_repayment", 50)]

    before = await count_entries(books)
    last = await books.repay(loan, "250")
    assert await count_entries(books) == before + 1  # one entry pays the loan and the fee
    assert await figures(books, loan) == ("closed", 0, 0, 800)
    row = await books.run(lambda s: s.get(LoanRepayment, last))
    assert (row.amount, row.penalties_applied) == (250, 250)
    lines = await books.all(
        select(JournalLine).where(JournalLine.journal_entry_id == row.journal_entry_id))
    assert {(x.account_id, x.debit_amount, x.credit_amount, x.sub_ledger_id) for x in lines} == {
        (books.accounts["cash_account_id"], 250, 0, loan.id),
        (books.accounts["fee_receivable_id"], 0, 250, loan.id)}


async def test_more_than_is_owed_with_penalties_is_refused(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    await books.penalty(loan, "500")
    count = await count_entries(books)
    with pytest.raises(ValueError):
        await books.repay(loan, await books.owed(loan) + 1)
    assert await count_entries(books) == count
    await books.repay(loan, await books.owed(loan))
    assert (await figures(books, loan))[0] == "closed"


async def test_paid_on_the_fees_page(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "12000")
    loan = await books.loan(ann, amount="12000")
    fee = await books.penalty(loan, "500")
    part = await books.collect(fee, "200")
    assert await figures(books, loan) == ("disbursed", 12000, 300, 200)
    await books.reverse("fee_collection", part)
    assert await figures(books, loan) == ("disbursed", 12000, 500, 0)

    await books.repay(loan, "12000")
    assert await figures(books, loan) == ("disbursed", 0, 500, 0)
    last = await books.collect(fee, "500")
    assert await figures(books, loan) == ("closed", 0, 0, 500)
    assert await books.free(ann) == 12000
    # Taken back: the loan runs again until the penalty is settled.
    await books.reverse("fee_collection", last)
    assert await figures(books, loan) == ("disbursed", 0, 500, 0)
    assert (await fresh(books, loan)).closed_at is None
    await books.repay(loan, "500")
    assert await figures(books, loan) == ("closed", 0, 0, 500)


async def test_a_reversed_repayment_puts_the_penalty_back(books: Books) -> None:  # noqa: F811
    loan = await books.loan(await books.member("Ann", "12000"), amount="12000")
    fee = await books.penalty(loan, "500")
    before = await books.loan_state(loan)
    payment = await books.repay(loan, "12500")
    assert (await figures(books, loan))[0] == "closed"

    (paid,) = await books.collections(fee)
    with pytest.raises(CannotReverse, match="Reverse the repayment on the loan"):
        await books.run(books.ask("fee_collection", paid.id))

    await books.reverse("loan_repayment", payment)
    assert await books.loan_state(loan) == before
    assert (await fee_row(books, fee)).status == "assessed"
    assert await figures(books, loan) == ("disbursed", 12000, 500, 0)
    await books.repay(loan, "12500")
    assert await figures(books, loan) == ("closed", 0, 0, 500)


async def test_a_repayment_is_kept_once_its_penalty_was_waived(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    fee = await books.penalty(loan, "500")
    payment = await books.repay(loan, "12200")
    await waive(books, fee)
    assert await figures(books, loan) == ("closed", 0, 0, 200)
    with pytest.raises(CannotReverse, match="penalty that is now waived"):
        await books.run(books.ask("loan_repayment", payment))
    assert await figures(books, loan) == ("closed", 0, 0, 200)


async def test_paid_from_savings_and_by_payroll(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "20000")
    loan = await books.loan(amount="12000", borrower=ann)
    await books.penalty(loan, "500")
    await books.repay(loan, "12100", savings=await books.account_of(ann))
    assert await figures(books, loan) == ("disbursed", 0, 400, 100)

    async def batch(s: Any) -> None:
        made = await PayrollBatchService(s).submit_batch(
            rows=[{"member_id": str(ann), "amount": "400"}], source_format="json",
            actor_id=STAFF, idempotency_key=f"pb-{ann}",
            clearing_account_id=books.accounts["payroll_clearing_id"],
        )
        await s.commit()
        await ApprovalService(s).approve(request_id=made.approval_request_id, actor_user_id=CHECKER)

    await books.run(batch)
    (line,) = await books.all(select(PayrollBatchLine).where(PayrollBatchLine.member_id == ann))
    assert (line.status, line.error_reason) == ("applied", None)
    assert await figures(books, loan) == ("closed", 0, 0, 500)


async def test_a_write_off_and_a_recovery_leave_the_penalty(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    fee = await books.penalty(loan, "500")
    await write_off(books, loan, "12000")
    assert await figures(books, loan) == ("written_off", 0, 500, 0)
    await books.run(lambda s: s.execute(text(
        "UPDATE loans SET gl_loan_loss_expense_id = "
        "(SELECT id FROM chart_of_accounts WHERE code = '5100')")))
    await books.run(lambda s: LoanWriteOffService(s).recover(
        loan_id=loan.id, amount=D("1000"), reason="x", actor_id=STAFF,
        idempotency_key=f"rc-{loan.id}"))
    assert await figures(books, loan) == ("in_arrears", 1000, 500, 0)
    await books.repay(loan, "1100")
    assert await figures(books, loan) == ("in_arrears", 0, 400, 100)
    await books.collect(fee, "400")
    assert await figures(books, loan) == ("closed", 0, 0, 500)

    # Still payable under Fees while written off, which it stays.
    other = await books.loan(amount="12000")
    fee = await books.penalty(other, "500")
    await write_off(books, other, "12000")
    await books.collect(fee, "500")
    assert await figures(books, other) == ("written_off", 0, 0, 500)


async def test_new_terms_leave_the_penalty_alone(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    await books.penalty(loan, "500")

    def change() -> Any:
        return books.run(lambda s: LoanRestructuringService(s)._execute_restructuring(
            loan_id=loan.id, restructuring_type="term_extension", periods_added=2, reason="x",
            actor_id=STAFF, idempotency_key=str(uuid.uuid4()), approval_request_id=None,
        ))

    await change()
    assert await figures(books, loan) == ("disbursed", 12000, 500, 0)
    await books.repay(loan, "12000")
    with pytest.raises(ValueError, match="Only penalties are owed"):
        await change()
    await books.repay(loan, "500")
    assert (await figures(books, loan))[0] == "closed"


async def test_only_a_running_loan_is_charged(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    await books.repay(loan, "12000")
    count = await count_entries(books)
    with pytest.raises(ValueError, match="is closed. Only a loan that is being repaid"):
        await books.penalty(loan, "500")
    assert await count_entries(books) == count

    # An account shared with the loan's principal would mix the two up.
    other = await books.loan(amount="12000")
    principal = (await books.rows(
        f"SELECT code FROM chart_of_accounts WHERE id = '{books.accounts['principal_recv_id']}'"  # noqa: S608
    ))[0][0]

    async def charge(s: Any) -> None:
        fee_type = FeeType(
            code="MIX", name="Mixed", applicable_to="loan", amount_kind="fixed", amount=D("5"),
            currency="UGX", trigger_kind="manual", requires_collection=False,
            gl_income_account_code="4200", gl_receivable_account_code=principal)
        s.add(fee_type)
        await s.flush()
        await FeeAssessmentService(s).assess(
            fee_type=fee_type, target_type="loan", target_id=other.id, period_start=date.today(),
            period_end=None, triggered_by_event_id=None, actor=STAFF, idempotency_key="MIX")

    with pytest.raises(ValueError, match="Use a separate account for penalties"):
        await books.run(charge)


async def test_everything_at_the_same_moment(books: Books) -> None:  # noqa: F811
    """A repayment, a payment under Fees and a waiver of the same penalty: it is settled once."""
    for _ in range(4):
        loan = await books.loan(amount="12000")
        fee = await books.penalty(loan, "500")
        await books.repay(loan, "12000")
        request = await books.run(ask(fee))
        done = await asyncio.wait_for(asyncio.gather(
            books.repay(loan, "500"), books.collect(fee, "500"), books.run(books.agree(request)),
            return_exceptions=True), 30)
        assert sum(not isinstance(d, Exception) for d in done) == 1, done
        assert (await figures(books, loan))[:3] == ("closed", 0, 0)


async def test_charging_while_the_last_repayment_comes_in(books: Books) -> None:  # noqa: F811
    for _ in range(4):
        loan = await books.loan(amount="12000")
        done = await asyncio.wait_for(asyncio.gather(
            books.repay(loan, "12000"), books.penalty(loan, "500"), return_exceptions=True), 30)
        charged = not isinstance(done[1], Exception)
        assert not isinstance(done[0], Exception), done
        assert (await figures(books, loan))[:3] == (
            ("disbursed", 0, 500) if charged else ("closed", 0, 0))


async def test_the_nightly_check_reports_a_difference(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    await books.penalty(loan, "500")
    assert await _reconcile_for_tenant(TEST_TENANT_SCHEMA, books.engine) == 0
    await books.run(lambda s: s.execute(
        update(Loan).where(Loan.id == loan.id).values(accrued_penalties=D("0"))))
    assert await _reconcile_for_tenant(TEST_TENANT_SCHEMA, books.engine) == 1
    assert (await fresh(books, loan)).accrued_penalties == 0  # reported, not changed
    (entry,) = await books.all(select(TenantAuditLog).where(
        TenantAuditLog.record_id == loan.id,
        TenantAuditLog.operation == "loan_snapshot_drift_detected"))
    assert D(entry.after_state["penalties_owed"]) == 500


async def test_the_portfolio_and_the_member_statement_show_it(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    loan = await books.loan(amount="12000", borrower=ann)
    fee = await books.penalty(loan, "500")
    await books.collect(fee, "200")

    async def portfolio(s: Any) -> Any:
        await LoanPortfolioService(s).materialize(as_of_date=date.today())
        rows = await s.execute(text(
            "SELECT outstanding_principal, accrued_penalties FROM report_loan_portfolio_rows"))
        found = rows.all()
        await s.execute(text("DELETE FROM report_loan_portfolio_rows"))
        return found

    assert await books.run(portfolio) == [(12000, 300)]

    async def statement(s: Any) -> Any:
        return await MemberStatementService(s).build_context(
            await s.get(Member, ann), from_date=None, to_date=None)

    from app.modules.exports.renderers import render_export
    from app.modules.reporting._base import render_html

    context = await books.run(statement)
    html = " ".join(render_html("member_statement.html", context).split())
    assert "penalties owed 300.0000" in html
    assert f"Late payment ({loan.loan_reference})" in html
    csv = render_export(export_type="full_record", format="csv", context=context, watermark="w")[0]
    assert b"Penalties Owed" in csv and b"300.0000" in csv


async def test_what_staff_and_the_member_see(books: Books) -> None:  # noqa: F811
    ann, bob = await books.member("Ann"), await books.member("Bob")
    await books.run(lambda s: s.execute(text("UPDATE members SET portal_enabled = true")))
    loan = await books.loan(amount="12000", borrower=ann)
    paid, waived = await books.penalty(loan, "500"), await books.penalty(loan, "300")
    own = await books.fee(ann, "100")
    await waive(books, waived)
    await books.repay(loan, "12200")

    async with sacco(books.engine) as x:
        officer = await x.staff("Loan officer")
        for r in (await x.call(officer, "GET", f"/credit/loans/{loan.id}"),
                  await x.c.get(f"/member/loans/{loan.id}", headers=member_headers(ann))):
            assert (D(r.json()["accrued_penalties"]), D(r.json()["total_owed"])) == (300, 300), r.text
            assert r.json()["status"] == "disbursed"
        r = await x.call(officer, "GET", f"/fees/assessments?loan_id={loan.id}")
        assert {f["id"] for f in r.json()} == {str(paid), str(waived)}
        detail = (await x.call(officer, "GET", f"/fees/assessments/{paid}")).json()
        assert [(c["method"], c["can_reverse"]) for c in detail["collections"]] == [
            ("loan_repayment", False)]

        r = await x.c.get("/member/fees", headers=member_headers(ann))
        seen = {f["id"]: f for f in r.json()}
        assert {k: (f["fee_name"], f["loan_reference"], f["status"], D(f["owed"]))
                for k, f in seen.items() if k != str(own)} == {
            str(paid): ("Late payment", loan.loan_reference, "partially_paid", 300),
            str(waived): ("Late payment", loan.loan_reference, "waived", 0)}
        assert (seen[str(own)]["loan_reference"], D(seen[str(own)]["owed"])) == (None, 100)
        assert "Member is ill" not in r.text
        assert (await x.c.get("/member/fees", headers=member_headers(bob))).json() == []
        r = await x.c.get(f"/member/loans/{loan.id}", headers=member_headers(bob))
        assert r.status_code == 404
