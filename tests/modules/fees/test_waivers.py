"""Waiving what is still owed on a fee or a loan penalty."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text, update

from app.core.audit.models import TenantAuditLog
from app.core.idempotency import IdempotencyConflict
from app.modules.credit.models import Loan
from app.modules.credit.services.statement import LoanStatementService
from app.modules.credit.services.write_off import LoanWriteOffService
from app.modules.fees.models import FeeAssessment, FeeType
from app.modules.fees.service import FeeAssessmentService, FeeCollectionService
from app.modules.fees.waivers import CannotWaive, FeeWaiverService, NothingToWaive
from app.modules.ledger.models import JournalEntry, JournalLine
from app.modules.ledger.reversible import CannotReverse
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.models.tenant import ApprovalSettings, TenantApprovalRequest
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.models import Member
from app.modules.reporting.services.fee_collection import (
    FeeCollectionService as FeeReportService,
)
from app.modules.reporting.services.member_statement import MemberStatementService
from tests.modules.credit.test_guarantor_enforcement import CHECKER, STAFF
from tests.modules.reversals.scene import Books, books, count_entries  # noqa: F401
from tests.security.conftest import member_headers
from tests.security.staff_roles import sacco

D = Decimal


def ask(fee: uuid.UUID, key: str | None = None, **more: Any) -> Any:
    async def step(s: Any) -> uuid.UUID:
        request = await FeeWaiverService(s).request(
            **{"assessment_id": fee, "reason": "Member is ill", "requested_by": STAFF,
               "idempotency_key": key or f"wv-{uuid.uuid4()}", **more}
        )
        return request.id

    return step


async def waive(books: Books, fee: uuid.UUID) -> FeeAssessment:  # noqa: F811
    status, result = await books.run(books.agree(await books.run(ask(fee))))
    assert status == "executed", result
    return await row(books, fee)


async def row(books: Books, fee: uuid.UUID) -> FeeAssessment:  # noqa: F811
    return await books.run(lambda s: s.get(FeeAssessment, fee))


async def balances(books: Books) -> tuple[Decimal, Decimal]:  # noqa: F811
    """(fees receivable, fee income)."""

    async def step(s: Any) -> Any:
        ledger = LedgerService(s)
        return (
            await ledger.get_account_balance(books.accounts["fee_receivable_id"]),
            await ledger.get_account_balance(books.accounts["fee_income_id"]),
        )

    return await books.run(step)


async def penalty(books: Books, loan: Loan, amount: str) -> uuid.UUID:  # noqa: F811
    """A charge on a loan, counted by the loan as its event consumer would."""

    async def step(s: Any) -> uuid.UUID:
        code = f"PEN_{uuid.uuid4().hex[:6]}"
        fee_type = FeeType(
            code=code, name="Late payment", applicable_to="loan", amount_kind="fixed",
            amount=D(amount), currency="UGX", trigger_kind="manual", requires_collection=False,
            gl_income_account_code="4200", gl_receivable_account_code="1400",
        )
        s.add(fee_type)
        await s.flush()
        made = await FeeAssessmentService(s).assess(
            fee_type=fee_type, target_type="loan", target_id=loan.id, period_start=date.today(),
            period_end=None, triggered_by_event_id=None, actor=STAFF, idempotency_key=code,
        )
        return made.id

    return await books.run(step)


async def test_waiving_a_part_paid_fee_clears_the_rest(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "1000")
    await books.collect(fee, "400")
    request = await books.run(ask(fee))
    assert await balances(books) == (600, 1000)  # nothing yet
    assert (await row(books, fee)).status == "partially_paid"

    status, result = await books.run(books.agree(request))
    done = await row(books, fee)
    assert (status, D(result["waived_amount"])) == ("executed", 600)
    assert (done.status, done.waived_amount, done.waived_by, done.waiver_reason) == (
        "waived", 600, STAFF, "Member is ill")
    assert done.waived_at is not None
    assert await balances(books) == (0, 400)  # the income is what was really paid
    lines = await books.all(
        select(JournalLine).where(JournalLine.journal_entry_id == done.waiver_journal_entry_id))
    assert {(x.account_id, x.debit_amount, x.credit_amount) for x in lines} == {
        (books.accounts["fee_income_id"], 600, 0), (books.accounts["fee_receivable_id"], 0, 600)}
    payload = (await books.run(lambda s: s.get(TenantApprovalRequest, request))).payload
    assert (payload["member"], D(payload["amount"]), D(payload["already_paid"])) == ("Ann", 600, 400)


async def test_it_posts_to_the_accounts_the_fee_was_charged_to(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "1000")
    await books.run(lambda s: s.execute(update(FeeType).values(gl_income_account_code="gone")))
    await waive(books, fee)
    assert await balances(books) == (0, 0)


async def test_what_cannot_be_waived(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    paid, waived = await books.fee(ann, "100"), await books.fee(ann, "100")
    await books.collect(paid, "100")
    await waive(books, waived)
    count = await count_entries(books)
    for fee, error in ((paid, "already paid"), (waived, "already waived")):
        with pytest.raises(CannotWaive, match=error):
            await books.run(ask(fee))
    with pytest.raises(NothingToWaive):
        await books.run(ask(uuid.uuid4()))
    with pytest.raises(ValueError, match="cannot be collected"):
        await books.collect(waived, "10")
    assert await count_entries(books) == count


async def test_the_same_request_twice_is_one_request(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "100")
    first = await books.run(ask(fee, "k"))
    assert await books.run(ask(fee, "k")) == first
    with pytest.raises(IdempotencyConflict):
        await books.run(ask(fee, "k", reason="Something else"))
    with pytest.raises(CannotWaive, match="already waiting"):
        await books.run(ask(fee))
    # Refused: it can be asked for again.
    await books.run(lambda s: ApprovalService(s).reject(
        request_id=first, actor_user_id=CHECKER, reason="No"))
    assert (await row(books, fee)).status == "assessed"
    assert await books.run(ask(fee)) != first


async def test_many_people_at_once_waive_it_once(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "1000")
    asked = await asyncio.gather(*(books.run(ask(fee)) for _ in range(6)), return_exceptions=True)
    (request,) = [a for a in asked if isinstance(a, uuid.UUID)]
    assert all(isinstance(a, CannotWaive) for a in asked if a != request), asked

    before = await count_entries(books)
    done = await asyncio.gather(
        *(books.run(books.agree(request, uuid.uuid4())) for _ in range(6)), return_exceptions=True)
    assert sum(isinstance(d, tuple) and d[0] == "executed" for d in done) == 1, done
    assert await count_entries(books) == before + 1
    assert await balances(books) == (0, 0)


async def test_paying_and_waiving_at_the_same_moment(books: Books) -> None:  # noqa: F811
    """Whichever comes first, nothing is owed or taken twice."""
    for amount in ("300", "1000"):
        fee = await books.fee(await books.member("Ann"), "1000")
        request = await books.run(ask(fee))
        await asyncio.gather(
            books.run(books.agree(request)), books.collect(fee, amount), return_exceptions=True)
        paid = sum((c.amount for c in await books.collections(fee)), D(0))
        now = await row(books, fee)
        assert (now.status, paid + (now.waived_amount or 0)) in (("waived", 1000), ("paid", 1000))
        assert (await balances(books))[0] == 0


async def test_only_what_the_approver_agreed_to(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "1000")
    payment = await books.collect(fee, "400")
    request = await books.run(ask(fee))
    # A payment is taken back meanwhile: more is owed than the request says.
    await books.reverse("fee_collection", payment)
    with pytest.raises(CannotWaive, match=r"1,000\.00 is owed .* more than the 600\.00"):
        await books.run(books.agree(request))
    assert (await row(books, fee)).status == "assessed"
    # Paid some of it: the rest is waived, no more.
    await books.collect(fee, "700")
    assert (await books.run(books.agree(request)))[0] == "executed"
    assert (await row(books, fee)).waived_amount == 300
    assert await balances(books) == (0, 700)


async def test_payments_of_a_waived_fee_stay(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "1000")
    payment = await books.collect(fee, "400")
    reversal = await books.run(books.ask("fee_collection", payment))
    await waive(books, fee)
    with pytest.raises(CannotReverse, match="This fee is waived"):
        await books.run(books.agree(reversal))
    with pytest.raises(CannotReverse, match="This fee is waived"):
        await books.run(books.ask("fee_collection", payment))
    assert await balances(books) == (0, 400)


async def test_savings_are_left_alone_while_a_waiver_waits(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "0")
    fee = await books.fee(ann, "300", from_savings=True)
    request = await books.run(ask(fee))
    await books.deposit(ann, "1000")

    async def daily_retry(s: Any) -> Any:
        assessment = await s.get(FeeAssessment, fee)
        return await FeeCollectionService(s).auto_collect(
            assessment=assessment, fee_type=await s.get(FeeType, assessment.fee_type_id),
            idempotency_key=f"day-{uuid.uuid4()}",
            receivable_account_id=books.accounts["fee_receivable_id"],
        )

    assert await books.run(daily_retry) is None
    assert await books.free(ann) == 1000
    await books.run(lambda s: ApprovalService(s).reject(
        request_id=request, actor_user_id=CHECKER, reason="No"))
    assert await books.run(daily_retry) is not None
    assert await books.free(ann) == 700


async def test_large_waivers_need_two_people(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    large, small = await books.fee(ann, "1000"), await books.fee(ann, "1000")
    await books.collect(small, "600")  # only what is still owed counts

    async def limit(s: Any) -> None:
        s.add(ApprovalSettings(two_approver_amount=D("500")))

    await books.run(limit)
    request = await books.run(ask(large))
    assert (await books.run(books.agree(request)))[0] == "pending"
    assert (await row(books, large)).status == "assessed"
    assert (await books.run(books.agree(request, uuid.uuid4())))[0] == "executed"
    assert (await waive(books, small)).status == "waived"


async def test_a_penalty_comes_off_the_loan(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    loan = await books.loan(amount="12000", borrower=ann)
    fee = await penalty(books, loan, "500")
    await books.collect(fee, "200")
    await books.run(lambda s: s.execute(update(Loan).values(accrued_penalties=D("300"))))
    request = await books.run(ask(fee))
    payload = (await books.run(lambda s: s.get(TenantApprovalRequest, request))).payload
    assert (payload["member"], payload["loan"]) == ("Ann", loan.loan_reference)
    await books.run(books.agree(request))

    after = await books.run(lambda s: s.get(Loan, loan.id))
    assert (after.accrued_penalties, after.outstanding_principal, after.status) == (
        0, 12000, "disbursed")
    waived = await row(books, fee)
    lines = await books.all(
        select(JournalLine).where(JournalLine.journal_entry_id == waived.waiver_journal_entry_id))
    assert {(x.sub_ledger_type, x.sub_ledger_id) for x in lines} == {("loan", loan.id)}

    statement = await books.run(lambda s: LoanStatementService(s).get_statement(loan_id=loan.id))
    assert [(x.line_type, x.debit, x.credit) for x in statement if "penalty" in x.line_type] == [
        ("penalty_assessed", 500, 0), ("penalty_payment", 0, 200), ("penalty_waived", 0, 300)]
    assert statement[-1].running_balance == 12000
    assert not any("ill" in x.description for x in statement)


async def test_a_penalty_the_loan_never_counted(books: Books) -> None:  # noqa: F811
    """No event tells the loan about penalties today, so it often holds none."""
    loan = await books.loan(amount="12000")
    fee = await penalty(books, loan, "500")
    await waive(books, fee)
    assert (await books.run(lambda s: s.get(Loan, loan.id))).accrued_penalties == 0
    assert await balances(books) == (0, 0)


async def test_a_loan_that_owed_only_the_penalty_is_closed(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann", "12000")
    loan = await books.loan(ann, amount="12000")
    fee = await penalty(books, loan, "500")
    await books.run(lambda s: s.execute(update(Loan).values(accrued_penalties=D("500"))))
    payment = await books.repay(loan, await books.owed(loan))
    open_still = await books.run(lambda s: s.get(Loan, loan.id))
    assert (open_still.status, open_still.closed_at) == ("disbursed", None)
    await waive(books, fee)
    closed = await books.run(lambda s: s.get(Loan, loan.id))
    assert (closed.status, closed.closed_at is not None) == ("closed", True)
    assert await books.free(ann) == 12000
    # Taking the repayment back opens the loan again; the penalty stays waived.
    await books.reverse("loan_repayment", payment)
    again = await books.run(lambda s: s.get(Loan, loan.id))
    assert (again.status, again.outstanding_principal, again.accrued_penalties) == (
        "disbursed", 12000, 0)
    assert await books.free(ann) == 0


async def test_a_penalty_on_a_written_off_loan(books: Books) -> None:  # noqa: F811
    loan = await books.loan(amount="12000")
    fee = await penalty(books, loan, "500")

    async def write_off(s: Any) -> None:
        await LoanWriteOffService(s)._execute_write_off(
            loan=await s.get(Loan, loan.id), amount=D("12000"), reason="x", actor_id=STAFF,
            idem_key=str(uuid.uuid4()), loan_loss_account_code="5100")

    await books.run(write_off)
    await waive(books, fee)
    after = await books.run(lambda s: s.get(Loan, loan.id))
    assert (after.status, after.total_written_off) == ("written_off", 12000)
    assert (await balances(books))[0] == 0


async def test_who_asked_who_agreed_and_who_refused_is_recorded(books: Books) -> None:  # noqa: F811
    fee = await books.fee(await books.member("Ann"), "100")

    async def entries(table: str, record: uuid.UUID) -> list[Any]:
        rows = await books.all(
            select(TenantAuditLog)
            .where(TenantAuditLog.table_name == table, TenantAuditLog.record_id == record)
            .order_by(TenantAuditLog.occurred_at))
        return [(r.operation, r.after_state or {}) for r in rows]

    refused = await books.run(ask(fee))
    await books.run(lambda s: ApprovalService(s).reject(
        request_id=refused, actor_user_id=CHECKER, reason="No"))
    await waive(books, fee)
    steps = [s["status"] for op, s in await entries("fee_assessments", fee) if op == "waive"]
    assert steps == ["waiver requested", "waiver requested", "waived"]
    assert any(
        (s.get("decision"), s.get("reason")) == ("rejected", "No")
        for _, s in await entries("approval_requests", refused)
    )


async def test_report_and_statement_show_it(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    fee = await books.fee(ann, "1000")
    await books.collect(fee, "400")
    await waive(books, fee)

    async def report(s: Any) -> Any:
        today = date.today()
        await FeeReportService(s).materialize(period_start=today, period_end=today)
        found = (await s.execute(text(
            "SELECT assessed_total, collected_total, waived_total, outstanding_total "
            "FROM report_fee_collection_rows"))).all()
        await s.execute(text("DELETE FROM report_fee_collection_rows"))
        return [tuple(r) for r in found]

    assert await books.run(report) == [(1000, 400, 600, 0)]

    async def statement(s: Any) -> Any:
        return await MemberStatementService(s).build_context(
            await s.get(Member, ann), from_date=None, to_date=None)

    from app.modules.exports.renderers import render_export
    from app.modules.reporting._base import render_html

    context = await books.run(statement)
    html = " ".join(render_html("member_statement.html", context).split())
    assert f"Waived: 600.0000 on {date.today()}" in html
    assert "Member is ill" not in html
    csv = render_export(export_type="full_record", format="csv", context=context, watermark="w")[0]
    assert b"waived,600.0000" in csv


@pytest.mark.real_permissions
async def test_the_cashier_asks_and_the_manager_or_admin_approves(books: Books) -> None:  # noqa: F811
    ann = await books.member("Ann")
    await books.run(lambda s: s.execute(text("UPDATE members SET portal_enabled = true")))
    one, two = await books.fee(ann, "500"), await books.fee(ann, "700")

    def body(**more: Any) -> dict[str, Any]:
        return {"reason": "Member is ill", "idempotency_key": f"wv-{uuid.uuid4()}", **more}

    async with sacco(books.engine) as x:
        cashier, manager = await x.staff("Cashier"), await x.staff("Manager")
        officer, admin = await x.staff("Loan officer"), await x.staff(is_admin=True)
        both = await x.staff("Cashier", "Manager")
        url = f"/fees/assessments/{one}"

        for who in (manager, officer, admin):
            r = await x.call(who, "POST", f"{url}/waive", body())
            assert r.status_code == 403, r.text
        for bad in ({"reason": " x "}, {"reason": "x" * 501}, {"idempotency_key": ""}):
            assert (await x.call(cashier, "POST", f"{url}/waive", body(**bad))).status_code == 422
        r = await x.call(cashier, "POST", f"/fees/assessments/{uuid.uuid4()}/waive", body())
        assert r.status_code == 404
        assert (await x.call(cashier, "GET", url)).json()["can_waive"] is True

        r = await x.call(cashier, "POST", f"{url}/waive", body())
        assert (r.status_code, r.json()["status"]) == (202, "pending"), r.text
        first = r.json()["approval_request_id"]
        shown = (await x.call(officer, "GET", url)).json()
        assert (shown["waiver_request_id"], shown["can_waive"], D(shown["owed"])) == (first, False, 500)
        r = await x.call(cashier, "POST", f"{url}/waive", body())
        assert (r.status_code, "already waiting" in r.json()["detail"]) == (409, True)
        for who in (cashier, officer):
            r = await x.call(who, "POST", f"/approvals/{first}/approve", {})
            assert r.status_code == 403, r.text
        r = await x.call(manager, "POST", f"/approvals/{first}/approve", {})
        assert r.json()["status"] == "executed", r.text
        shown = (await x.call(officer, "GET", url)).json()
        assert (shown["status"], D(shown["waived_amount"]), D(shown["owed"])) == ("waived", 500, 0)
        assert (shown["can_waive"], shown["waiver_reason"]) == (False, "Member is ill")

        r = await x.call(both, "POST", f"/fees/assessments/{two}/waive", body())
        second = r.json()["approval_request_id"]
        r = await x.call(both, "POST", f"/approvals/{second}/approve", {})
        assert r.status_code in (400, 409), r.text
        r = await x.call(admin, "POST", f"/approvals/{second}/approve", {})
        assert r.json()["status"] == "executed", r.text

        r = await x.c.get("/member/fees", headers=member_headers(ann))
        for f in r.json():
            assert (f["status"], f["waived_by"], f["waiver_reason"]) == ("waived", None, None)
            assert D(f["waived_amount"]) == D(f["amount"])
        by_hand = await x.staff("Cashier", is_admin=True)
        r = await x.call(by_hand, "POST", "/approvals", {
            "operation_type": "fees.waive", "payload": {"assessment_id": str(one)},
            "required_approvals": 1})
        assert r.status_code == 400, r.text
    assert len(await books.all(
        select(JournalEntry.id).where(JournalEntry.reference.like("FEE-WAIVE-%")))) == 2
