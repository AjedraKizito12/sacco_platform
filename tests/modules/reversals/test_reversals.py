"""Taking a payment back: once, whole, and with the books still agreeing."""
from __future__ import annotations

import asyncio
import random
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.idempotency import IdempotencyConflict
from app.modules.credit.models import (
    Loan,
    LoanGuarantorLien,
    LoanInstallment,
    LoanRepayment,
    PayrollBatchLine,
)
from app.modules.credit.services.payroll import PayrollBatchService
from app.modules.credit.services.restructuring import LoanRestructuringService
from app.modules.credit.services.reversal import LoanRepaymentReversalService
from app.modules.credit.services.statement import LoanStatementService
from app.modules.credit.services.write_off import LoanWriteOffService
from app.modules.fees.models import FeeAssessment, FeeType
from app.modules.fees.service import FeeCollectionService
from app.modules.ledger.models import JournalEntry
from app.modules.ledger.reversible import CannotReverse
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.models.tenant import ApprovalSettings, TenantApprovalRequest
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.models import Member
from app.modules.reporting.services.fee_collection import (
    FeeCollectionService as FeeReportService,
)
from app.modules.reporting.services.member_statement import MemberStatementService
from app.modules.reporting.services.savings_statement import SavingsStatementService
from app.modules.reversals.service import ReversalService
from app.modules.savings.models import SavingsAccount, SavingsTransaction
from app.modules.savings.service import SavingsService
from app.modules.shares.models import ShareTransaction
from app.modules.shares.service import ShareService
from tests.modules.credit.test_guarantor_enforcement import CHECKER, STAFF
from tests.modules.credit.test_service import _new_session
from tests.modules.reversals.scene import Books, count_entries

D = Decimal


async def _one_of_each(books: Books) -> dict[str, uuid.UUID]:
    member = await books.member("Ann")
    loan = await books.loan(amount="12000")
    return {
        "savings_transaction": await books.paid_in(member, "5000"),
        "share_transaction": (await books.shares(member, 3))[1],
        "fee_collection": await books.collect(await books.fee(member, "900"), "900"),
        "loan_repayment": await books.repay(loan, "2500"),
    }


KINDS = ("savings_transaction", "share_transaction", "fee_collection", "loan_repayment")


# ── Every kind ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
async def test_each_kind_is_reversed_once_with_an_opposite_linked_entry(
    books: Books, kind: str
) -> None:
    payments = await _one_of_each(books)
    before = await books.originals()

    row_id = await books.reverse(kind, payments[kind])

    assert before <= await books.originals()  # nothing already recorded has changed
    (entry,) = await books.all(select(JournalEntry).where(JournalEntry.reversal_of_id.is_not(None)))
    original = await books.run(lambda s: LedgerService(s).get_journal_entry(entry.reversal_of_id))
    assert entry.reversal_reason == "Entered twice"
    assert entry.reference == f"REV-{original.reference}"
    assert sorted((x.account_id, x.debit_amount, x.credit_amount, x.sub_ledger_id) for x in entry.lines) \
        == sorted((x.account_id, x.credit_amount, x.debit_amount, x.sub_ledger_id) for x in original.lines)
    await books.assert_books_agree()

    count = await count_entries(books)
    with pytest.raises(CannotReverse, match="already been reversed"):
        await books.run(books.ask(kind, payments[kind]))
    with pytest.raises(CannotReverse, match="itself a reversal"):
        await books.run(books.ask(kind, row_id))
    assert await count_entries(books) == count


@pytest.mark.parametrize("kind", KINDS)
async def test_a_second_waiting_request_is_refused_and_two_at_once_make_one(
    books: Books, kind: str
) -> None:
    payment = (await _one_of_each(books))[kind]
    asked = await asyncio.gather(
        *(books.run(books.ask(kind, payment)) for _ in range(4)), return_exceptions=True
    )
    assert sorted(type(a).__name__ for a in asked) == ["CannotReverse"] * 3 + ["UUID"]
    assert all("already waiting" in str(a) for a in asked if isinstance(a, CannotReverse))
    waiting = await books.all(select(TenantApprovalRequest).where(
        TenantApprovalRequest.operation_type == "transactions.reverse"))
    assert [r.status for r in waiting] == ["pending"]


@pytest.mark.parametrize("kind", KINDS)
async def test_two_requests_approved_at_the_same_moment_reverse_once(
    books: Books, kind: str
) -> None:
    """Two waiting requests can't normally exist. If they did, one would win."""
    payment = (await _one_of_each(books))[kind]
    first = await books.run(books.ask(kind, payment))

    async def copy(s: Any) -> uuid.UUID:
        row = await s.get(TenantApprovalRequest, first)
        twin = TenantApprovalRequest(
            operation_type=row.operation_type, payload={**row.payload, "idempotency_key": "twin"},
            requested_by=STAFF, requested_at=row.requested_at, required_approvals=1,
            status="pending",
        )
        s.add(twin)
        await s.flush()
        return twin.id

    second = await books.run(copy)
    done = await asyncio.gather(
        books.run(books.agree(first)), books.run(books.agree(second)), return_exceptions=True
    )
    won = [d for d in done if isinstance(d, tuple)]
    lost = [d for d in done if isinstance(d, CannotReverse)]
    assert ([w[0] for w in won], len(lost)) == (["executed"], 1), done
    assert len(await books.all(
        select(JournalEntry.id).where(JournalEntry.reversal_of_id.is_not(None)))) == 1
    statuses = await books.all(select(TenantApprovalRequest.status).where(
        TenantApprovalRequest.id.in_([first, second])))
    assert sorted(statuses) == ["executed", "pending"]
    await books.assert_books_agree()


async def test_the_database_itself_refuses_a_second_reversal(books: Books) -> None:
    payment = await books.paid_in(await books.member("Ann"), "5000")
    await books.reverse("savings_transaction", payment)
    (first,) = await books.all(select(JournalEntry).where(JournalEntry.reversal_of_id.is_not(None)))

    async def insert(s: Any, **fields: Any) -> None:
        s.add(JournalEntry(
            reference="X", description="X", posted_by=STAFF, idempotency_key=str(uuid.uuid4()),
            **fields,
        ))
        await s.flush()

    with pytest.raises(IntegrityError, match="uq_je_reversal_of"):
        await books.run(
            lambda s: insert(s, reversal_of_id=first.reversal_of_id, reversal_reason="again"))
    for bad in ({"reversal_of_id": first.id}, {"reversal_of_id": first.id, "reversal_reason": " "},
                {"reversal_reason": "no entry"}):
        with pytest.raises(IntegrityError, match="ck_je_reversal"):
            await books.run(lambda s, bad=bad: insert(s, **bad))


async def test_a_retry_returns_the_same_request_and_another_payment_conflicts(books: Books) -> None:
    ann = await books.member("Ann")
    one, two = await books.paid_in(ann, "500"), await books.paid_in(ann, "700")
    same = await asyncio.gather(
        *(books.run(books.ask("savings_transaction", one, "key")) for _ in range(3))
    )
    assert len(set(same)) == 1
    with pytest.raises(IdempotencyConflict):
        await books.run(books.ask("savings_transaction", two, "key"))
    with pytest.raises(IdempotencyConflict):
        await books.run(books.ask("savings_transaction", one, "key", reason="Something else"))
    await books.run(books.agree(same[0]))
    # Even after it was carried out, a late retry is not an error.
    assert await books.run(books.ask("savings_transaction", one, "key")) == same[0]
    with pytest.raises(ValueError, match="not 'pending'"):
        await books.run(books.agree(same[0]))
    await books.assert_books_agree()


async def test_nobody_approves_their_own_reversal_and_a_refused_one_can_be_asked_again(
    books: Books,
) -> None:
    payment = await books.paid_in(await books.member("Ann"), "500")
    request = await books.run(books.ask("savings_transaction", payment))
    with pytest.raises(ValueError, match="Self-approval"):
        await books.run(books.agree(request, STAFF))
    count = await count_entries(books)
    await books.run(lambda s: ApprovalService(s).reject(
        request_id=request, actor_user_id=CHECKER, reason="It was a real deposit"))
    assert await count_entries(books) == count
    await books.reverse("savings_transaction", payment)
    await books.assert_books_agree()


async def test_request_approval_and_refusal_are_in_the_audit_log(books: Books) -> None:
    ann = await books.member("Ann")
    kept, undone = await books.paid_in(ann, "500"), await books.paid_in(ann, "700")
    refused = await books.run(books.ask("savings_transaction", kept))
    await books.run(lambda s: ApprovalService(s).reject(
        request_id=refused, actor_user_id=CHECKER, reason="It was a real deposit"))
    approved = await books.run(books.ask("savings_transaction", undone))
    await books.run(books.agree(approved))

    async def log(record: uuid.UUID) -> list[Any]:
        async def step(s: Any) -> list[Any]:
            return [
                (r.operation, r.after_state) for r in await s.execute(
                    text("SELECT operation, after_state FROM audit_log WHERE record_id = :id "
                         "ORDER BY occurred_at"), {"id": record})
            ]

        return await books.run(step)

    assert [(op, a["status"]) for op, a in await log(kept)] == [("reverse", "reversal requested")]
    asked, done = await log(undone)
    assert asked[1]["reason"] == "Entered twice"
    assert (done[1]["status"], done[1]["reason"], done[1]["amount"]) == (
        "reversed", "Entered twice", "700.0000")
    assert done[1]["requested_by"] == str(STAFF)
    assert done[1]["reversal_id"] == str(await books._newest(ann, "withdrawal"))
    assert {"decision": "rejected", "reason": "It was a real deposit"}.items() \
        <= (await log(refused))[1][1].items()
    assert {"decision": "approved", "approvals": 1}.items() <= (await log(approved))[1][1].items()


async def test_large_reversals_need_two_approvers(books: Books) -> None:
    ann = await books.member("Ann")
    small, large = await books.paid_in(ann, "1000"), await books.paid_in(ann, "1000.01")
    await books.run(lambda s: _add(s, ApprovalSettings(two_approver_amount=D("1000"))))
    assert (await books.run(books.agree(
        await books.run(books.ask("savings_transaction", small)))))[0] == "executed"
    request = await books.run(books.ask("savings_transaction", large))
    assert (await books.run(books.agree(request)))[0] == "pending"
    with pytest.raises(ValueError, match="already approved"):
        await books.run(books.agree(request))
    assert (await books.run(books.agree(request, uuid.uuid4())))[0] == "executed"


async def _add(session: Any, row: Any) -> None:
    session.add(row)


async def test_an_unexpected_failure_leaves_no_half_reversal(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    payment = await books.paid_in(await books.member("Ann"), "500")
    request = await books.run(books.ask("savings_transaction", payment))
    before = await books.originals()

    async def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("boom")

    with monkeypatch.context() as patch:
        patch.setattr(SavingsService, "record_reversal", broken)
        assert await books.run(books.agree(request)) == ("execution_failed", {"error": "boom"})
    assert await books.originals() == before
    await books.reverse("savings_transaction", payment)


async def test_nothing_is_reversed_for_a_member_who_left(books: Books) -> None:
    ann = await books.member("Ann")
    payment = await books.paid_in(ann, "500")
    await books.run(lambda s: s.execute(
        update(Member).where(Member.id == ann).values(status="exited")))
    with pytest.raises(CannotReverse, match="Ann has left the SACCO"):
        await books.run(books.ask("savings_transaction", payment))


# ── Savings ──────────────────────────────────────────────────────────────────


async def test_deposits_and_withdrawals_go_back(books: Books) -> None:
    ann = await books.member("Ann", "1000")
    deposit, withdrawal = await books.paid_in(ann, "500"), await books.paid_out(ann, "300")
    await books.reverse("savings_transaction", withdrawal)
    assert await books.free(ann) == D("1500")
    row = await books.reverse("savings_transaction", deposit)
    assert await books.free(ann) == D("1000")
    txn = await books.run(lambda s: s.get(SavingsTransaction, row))
    assert (txn.transaction_type, txn.amount) == ("withdrawal", D("500"))
    assert txn.narration == f"Reversal of deposit of {date.today():%d %b %Y}"
    await books.assert_books_agree()


async def test_a_spent_deposit_is_refused_when_asked_and_when_approved(books: Books) -> None:
    ann = await books.member("Ann")
    deposit = await books.paid_in(ann, "500")
    request = await books.run(books.ask("savings_transaction", deposit))
    await books.withdraw(ann, "1")

    match = r"500\.00 can't be reversed: only 499\.00 is still free"
    before = await books.originals()
    with pytest.raises(CannotReverse, match=match):
        await books.run(books.agree(request))
    row = await books.run(lambda s: s.get(TenantApprovalRequest, request))
    assert (row.status, await books.originals()) == ("pending", before)

    await books.deposit(ann, "1")
    assert (await books.run(books.agree(request)))[0] == "executed"
    assert await books.free(ann) == 0


async def test_a_deposit_held_as_a_guarantee_is_refused(books: Books) -> None:
    ann = await books.member("Ann")
    deposit = await books.paid_in(ann, "100000")
    await books.loan(ann)
    with pytest.raises(CannotReverse, match=r"only 0\.00 is still free.*loan guarantee"):
        await books.run(books.ask("savings_transaction", deposit))


async def test_the_minimum_balance_does_not_stop_a_deposit_reversal(books: Books) -> None:
    ann = await books.member("Ann")
    deposit = await books.paid_in(ann, "500")
    await books.run(lambda s: s.execute(update(SavingsAccount).values(minimum_balance=D("100"))))
    await books.reverse("savings_transaction", deposit)
    assert await books.free(ann) == 0


async def test_half_of_a_fee_or_loan_payment_is_not_reversed_alone(books: Books) -> None:
    ann = await books.member("Ann", "1000")
    await books.fee(ann, "100", from_savings=True)
    row = await books._newest(ann, "SYSTEM_DEBIT")
    with pytest.raises(CannotReverse, match="Reverse the fee payment"):
        await books.run(books.ask("savings_transaction", row))


async def test_a_withdrawal_and_a_deposit_reversal_cannot_spend_the_same_money(
    books: Books,
) -> None:
    ann = await books.member("Ann")
    deposit = await books.paid_in(ann, "500")
    request = await books.run(books.ask("savings_transaction", deposit))
    done = await asyncio.gather(
        books.run(books.agree(request)), books.withdraw(ann, "500"), return_exceptions=True
    )
    # The withdrawal reports its refusal as a failed run, the reversal by staying pending.
    assert sum(isinstance(d, BaseException) for d in done) == 1, done
    assert await books.free(ann) == 0
    await books.assert_books_agree()


# ── Shares ───────────────────────────────────────────────────────────────────


async def test_a_share_purchase_goes_back_at_the_price_paid(books: Books) -> None:
    ann = await books.member("Ann")
    account, purchase = await books.shares(ann, 5)
    await books.run(lambda s: s.execute(text("UPDATE share_products SET par_value = 2000")))
    row = await books.reverse("share_transaction", purchase)
    txn = await books.run(lambda s: s.get(ShareTransaction, row))
    assert (txn.transaction_type, txn.quantity, txn.amount) == ("redemption", 5, D("5000"))
    assert await books.run(lambda s: ShareService(s).get_balance(account)) == (0, 0)
    await books.assert_books_agree()


async def test_redeemed_shares_and_redemptions_are_refused(books: Books) -> None:
    ann = await books.member("Ann")
    account, purchase = await books.shares(ann, 5)
    request = await books.run(books.ask("share_transaction", purchase))
    await books.redeem(account, 2)
    match = "5 shares can't be reversed: the member now holds only 3"
    with pytest.raises(CannotReverse, match=match):
        await books.run(books.agree(request))
    (redemption,) = await books.all(
        select(ShareTransaction.id).where(ShareTransaction.transaction_type == "redemption"))
    with pytest.raises(CannotReverse, match="Only share purchases"):
        await books.run(books.ask("share_transaction", redemption))


# ── Fees ─────────────────────────────────────────────────────────────────────


async def test_a_reversed_fee_payment_is_owed_again(books: Books) -> None:
    fee = await books.fee(await books.member("Ann"), "1000")
    first, second = await books.collect(fee, "400"), await books.collect(fee, "600")

    async def status() -> tuple[str, bool]:
        row = await books.run(lambda s: s.get(FeeAssessment, fee))
        return row.status, row.paid_at is None

    await books.reverse("fee_collection", first)  # any order: only the total matters
    assert await status() == ("partially_paid", True)
    await books.reverse("fee_collection", second)
    assert await status() == ("assessed", True)
    assert [c.amount for c in await books.collections(fee)] == [400, 600, -400, -600]
    await books.assert_books_agree()
    await books.collect(fee, "1000")
    assert (await status())[0] == "paid"
    await books.assert_books_agree()


async def test_a_fee_taken_from_savings_goes_back_there_and_stays_there(books: Books) -> None:
    ann = await books.member("Ann", "1000")
    fee = await books.fee(ann, "300", from_savings=True)
    (collection,) = await books.collections(fee)
    assert await books.free(ann) == D("700")
    await books.reverse("fee_collection", collection.id)
    assert await books.free(ann) == D("1000")
    await books.assert_books_agree()

    async def daily_retry(s: Any) -> Any:
        assessment = await s.get(FeeAssessment, fee)
        fee_type = await s.get(FeeType, assessment.fee_type_id)
        return await FeeCollectionService(s).auto_collect(
            assessment=assessment, fee_type=fee_type, idempotency_key="tomorrow",
            receivable_account_id=books.accounts["fee_receivable_id"],
        )

    assert await books.run(daily_retry) is None
    assert await books.free(ann) == D("1000")


async def test_payments_of_a_waived_fee_are_refused(books: Books) -> None:
    fee = await books.fee(await books.member("Ann"), "1000")
    payment = await books.collect(fee, "400")
    await books.run(lambda s: s.execute(update(FeeAssessment).values(status="waived")))
    with pytest.raises(CannotReverse, match="This fee is waived"):
        await books.run(books.ask("fee_collection", payment))


# ── Loan repayments ──────────────────────────────────────────────────────────


async def test_repayments_come_off_one_by_one_back_to_the_first_day(books: Books) -> None:
    """Whatever was paid, each reversal restores exactly what was there before it."""
    chance = random.Random(7)  # noqa: S311
    ann, ben = await books.member("Ann", "60000"), await books.member("Ben", "60000")
    loan = await books.loan(ann, ben)
    for month in (1, 2, 3):
        await books.accrue(loan, month)
    states, payments = [], []
    while (owed := await books.owed(loan)) > 0:
        states.append(await books.loan_state(loan))
        amount = D(chance.randint(1, 3_000_000)) / 100
        payments.append(await books.repay(loan, min(amount, owed)))
    assert len(payments) > 4
    closed = await books.loan_state(loan)
    assert closed["loan"][6] == "closed"
    assert {h[1] for h in closed["holds"]} == {False}
    await books.assert_books_agree()

    while payments:
        if len(payments) > 1:
            with pytest.raises(CannotReverse, match="Only the latest repayment"):
                await books.run(books.ask("loan_repayment", payments[0]))
        await books.reverse("loan_repayment", payments.pop())
        assert await books.loan_state(loan) == states.pop()
        await books.assert_books_agree()

    # And the loan can be repaid all over again.
    await books.repay(loan, await books.owed(loan))
    assert (await books.loan_state(loan))["loan"][6] == "closed"
    await books.assert_books_agree()


async def test_a_reversal_does_not_count_as_a_repayment(books: Books) -> None:
    loan = await books.loan(amount="12000")
    first = await books.repay(loan, "1000")
    await books.reverse("loan_repayment", await books.repay(loan, "2000"))
    again = await books.run(lambda s: s.get(Loan, loan.id))
    kept = await books.run(lambda s: s.get(LoanRepayment, first))
    assert (again.last_repayment_amount, again.last_repayment_at) == (D("1000"), kept.created_at)
    await books.reverse("loan_repayment", first)
    again = await books.run(lambda s: s.get(Loan, loan.id))
    assert (again.last_repayment_amount, again.last_repayment_at) == (None, None)


async def test_a_reopened_loan_that_is_behind_goes_into_arrears(books: Books) -> None:
    loan = await books.loan(amount="12000")
    await books.overdue_since(loan, periods=2)
    payment = await books.repay(loan, await books.owed(loan))
    await books.reverse("loan_repayment", payment)
    state = await books.loan_state(loan)
    assert state["loan"][6] == "in_arrears"
    assert [i[3] for i in state["schedule"]] == ["overdue"] * 2 + ["pending"] * 10
    assert state["loan"][7] is None


async def test_interest_added_since_the_repayment_is_kept(books: Books) -> None:
    loan = await books.loan(amount="12000")
    payment = await books.repay(loan, "1500")
    before = await books.owed(loan)
    await books.accrue(loan, 3)
    interest = await books.owed(loan) - before
    assert interest > 0
    await books.reverse("loan_repayment", payment)
    assert await books.owed(loan) == before + D("1500") + interest
    await books.assert_books_agree()


async def test_a_repayment_from_savings_goes_back_to_savings(books: Books) -> None:
    ann = await books.member("Ann", "5000")
    loan = await books.loan(amount="12000", borrower=ann)
    payment = await books.repay(loan, "2000", savings=await books.account_of(ann))
    assert await books.free(ann) == D("3000")
    await books.reverse("loan_repayment", payment)
    assert await books.free(ann) == D("5000")
    await books.assert_books_agree()


async def test_a_released_pledge_that_was_spent_stops_the_reversal(books: Books) -> None:
    ann = await books.member("Ann", "100000")
    loan = await books.loan(ann)
    payment = await books.repay(loan, await books.owed(loan))
    request = await books.run(books.ask("loan_repayment", payment))
    await books.withdraw(ann, "1")

    before = await books.loan_state(loan)
    match = r"Ann guaranteed this loan.* hold 100,000\.00 more .* only 99,999\.00 is free"
    with pytest.raises(CannotReverse, match=match):
        await books.run(books.agree(request))
    assert await books.loan_state(loan) == before
    await books.deposit(ann, "1")
    assert (await books.run(books.agree(request)))[0] == "executed"
    assert await books.free(ann) == 0


async def test_a_guarantor_who_left_stops_the_reversal(books: Books) -> None:
    ann = await books.member("Ann", "100000")
    loan = await books.loan(ann)
    payment = await books.repay(loan, "50000")
    await books.run(lambda s: s.execute(
        update(Member).where(Member.id == ann).values(status="exited")))
    with pytest.raises(CannotReverse, match="Ann guaranteed this loan and has since left"):
        await books.run(books.ask("loan_repayment", payment))


async def test_the_reversal_waits_for_a_guarantor_withdrawing(books: Books) -> None:
    ann = await books.member("Ann", "100000")
    loan = await books.loan(ann)
    payment = await books.repay(loan, await books.owed(loan))
    request = await books.run(books.ask("loan_repayment", payment))
    account = await books.account_of(ann)

    session = await _new_session(books.engine)
    try:
        await SavingsService(session).check_withdrawal(account, D("1000"), lock=True)
        waiting = asyncio.create_task(books.run(books.agree(request)))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await session.rollback()
        assert (await asyncio.wait_for(waiting, 10))[0] == "executed"
    finally:
        await session.close()


async def test_a_written_off_loan_is_refused(books: Books) -> None:
    async def write_off(s: Any, loan: Loan) -> None:
        await LoanWriteOffService(s)._execute_write_off(
            loan=await s.get(Loan, loan.id), amount=D("1000"), reason="x", actor_id=STAFF,
            idem_key=str(uuid.uuid4()), loan_loss_account_code="5100",
        )

    plain = await books.loan(amount="12000")
    payment = await books.repay(plain, "2000")
    await books.run(lambda s: write_off(s, plain))
    with pytest.raises(CannotReverse, match="written off or recovered after the repayment"):
        await books.run(books.ask("loan_repayment", payment))
    # A repayment made after the write-off can still be taken back.
    later = await books.repay(plain, "500")
    await books.reverse("loan_repayment", later)

    guaranteed = await books.loan(await books.member("Ann", "12000"), amount="12000")
    await books.run(lambda s: write_off(s, guaranteed))
    payment = await books.repay(guaranteed, "2000")
    with pytest.raises(CannotReverse, match="holds can't be put back"):
        await books.run(books.ask("loan_repayment", payment))


@pytest.mark.parametrize("change", ["term_extension", "payment_holiday"])
async def test_changed_terms_stop_earlier_reversals_but_not_later_ones(
    books: Books, change: str
) -> None:
    ann = await books.member("Ann", "12000")
    loan = await books.loan(ann, amount="12000")
    early = await books.repay(loan, "3333.33")
    await books.run(lambda s: LoanRestructuringService(s)._execute_restructuring(
        loan_id=loan.id, restructuring_type=change, periods_added=2, reason="x",
        actor_id=STAFF, idempotency_key=str(uuid.uuid4()), approval_request_id=None,
    ))
    with pytest.raises(CannotReverse, match="terms were changed after this repayment"):
        await books.run(books.ask("loan_repayment", early))

    states, payments = [], []
    for amount in ("1234.56", "3000", None):
        states.append(await books.loan_state(loan))
        payments.append(await books.repay(loan, amount or await books.owed(loan)))
    while payments:
        await books.reverse("loan_repayment", payments.pop())
        assert await books.loan_state(loan) == states.pop()
        await books.assert_books_agree()


async def test_more_interest_than_the_new_schedule_holds(books: Books) -> None:
    """After new terms, old interest is paid against new installments and can overfill
    them. The part that never reached the schedule must not be taken off it."""
    loan = await books.loan(amount="12000")
    await books.run(lambda s: LoanRestructuringService(s)._execute_restructuring(
        loan_id=loan.id, restructuring_type="term_extension", periods_added=1, reason="x",
        actor_id=STAFF, idempotency_key=str(uuid.uuid4()), approval_request_id=None,
    ))
    for period in (1, 2, 3):
        await books.accrue(loan, period)
    first = await books.loan_state(loan)
    one = await books.repay(loan, "1500")
    second = await books.loan_state(loan)
    two = await books.repay(loan, await books.owed(loan))
    await books.reverse("loan_repayment", two)
    assert await books.loan_state(loan) == second
    await books.reverse("loan_repayment", one)
    assert await books.loan_state(loan) == first


async def test_an_overpaid_repayment_is_refused(books: Books) -> None:
    """Rows from before overpayments were refused have money the ledger never saw."""
    loan = await books.loan(amount="12000")
    entry = (await books.all(select(JournalEntry.id).limit(1)))[0]
    row = LoanRepayment(
        loan_id=loan.id, amount=D("110"), principal_applied=D("100"), interest_applied=D("0"),
        penalties_applied=D("0"), overpayment=D("10"), journal_entry_id=entry, posted_by=STAFF,
        payment_account_id=books.accounts["cash_account_id"], idempotency_key="old",
    )
    await books.run(lambda s: _add(s, row))
    with pytest.raises(CannotReverse, match="more than was owed"):
        await books.run(books.ask("loan_repayment", row.id))


async def test_a_payroll_repayment_is_reversed_against_the_payroll_account(books: Books) -> None:
    ann = await books.member("Ann")
    loan = await books.loan(amount="12000", borrower=ann)
    clearing = books.accounts["payroll_clearing_id"]

    async def batch(s: Any) -> None:
        made = await PayrollBatchService(s).submit_batch(
            rows=[{"member_id": str(ann), "amount": "2000"}], source_format="json",
            actor_id=STAFF, idempotency_key="pb", clearing_account_id=clearing,
        )
        await s.commit()
        await ApprovalService(s).approve(
            request_id=made.approval_request_id, actor_user_id=CHECKER)

    before = await books.loan_state(loan)
    await books.run(batch)
    (line,) = await books.all(select(PayrollBatchLine).where(PayrollBatchLine.member_id == ann))
    assert (line.status, line.error_reason) == ("applied", None)
    await books.reverse("loan_repayment", line.repayment_id)
    assert await books.loan_state(loan) == before
    assert await books.run(lambda s: LedgerService(s).get_account_balance(clearing)) == 0
    (line,) = await books.all(select(PayrollBatchLine).where(PayrollBatchLine.member_id == ann))
    assert line.status == "applied"  # what the batch did; the loan shows the reversal
    await books.assert_books_agree()


async def test_paying_and_reversing_at_the_same_moment(books: Books) -> None:
    """Whichever comes first, the loan ends up right."""
    loan = await books.loan(amount="12000")
    start = await books.owed(loan)
    request = await books.run(books.ask("loan_repayment", await books.repay(loan, "2000")))
    done = await asyncio.gather(
        books.run(books.agree(request)), books.repay(loan, "300"), return_exceptions=True
    )
    paid = D("300") + (0 if isinstance(done[0], tuple) else D("2000"))
    assert await books.owed(loan) == start - paid, done
    await books.assert_books_agree()


# ── Statements and reports ───────────────────────────────────────────────────


async def test_statements_show_both_entries(books: Books) -> None:
    ann = await books.member("Ann", "1000")
    await books.reverse("savings_transaction", await books.paid_in(ann, "500"))
    await books.reverse("savings_transaction", await books.paid_out(ann, "200"))
    await books.reverse("share_transaction", (await books.shares(ann, 2))[1])
    loan = await books.loan(amount="12000", borrower=ann)
    await books.reverse("loan_repayment", await books.repay(loan, "2000"))

    async def member_statement(s: Any) -> Any:
        member = await s.get(Member, ann)
        return await MemberStatementService(s).build_context(member, from_date=None, to_date=None)

    context = await books.run(member_statement)
    (savings,), (shares,) = context["savings"], context["shares"]
    assert [(x["type"], x["signed"], x["running"]) for x in savings["lines"]] == [
        ("deposit", 1000, 1000), ("deposit", 500, 1500), ("REVERSAL_DEBIT", -500, 1000),
        ("withdrawal", -200, 800), ("REVERSAL_CREDIT", 200, 1000),
    ]
    assert (shares["total_quantity"], shares["total_value"], len(shares["reversals"])) == (0, 0, 1)
    from app.modules.exports.renderers import render_export
    from app.modules.reporting._base import render_html

    html = render_html("member_statement.html", context)
    assert html.count(">Reversal<") == 3
    assert "Entered twice" not in html  # the reason is for staff
    assert b"REVERSAL_CREDIT" in render_export(
        export_type="savings_statement", format="csv", context=context, watermark="w"
    )[0]
    assert b"REVERSAL_DEBIT" in render_export(
        export_type="share_statement", format="csv", context=context, watermark="w"
    )[0]

    async def monthly(s: Any) -> Any:
        today = date.today()
        await SavingsStatementService(s).materialize(period_start=today, period_end=today)
        return await SavingsStatementService(s).get_savings_statement(member_id=ann)

    _, lines = await books.run(monthly)
    assert [x.transaction_type for x in lines] == [x["type"] for x in savings["lines"]]
    assert lines[-1].running_balance == 1000

    statement = await books.run(lambda s: LoanStatementService(s).get_statement(loan_id=loan.id))
    kinds = [x.line_type for x in statement]
    assert "repayment" in kinds and "repayment_reversal" in kinds
    assert statement[-1].running_balance == await books.owed(loan)


async def test_the_fee_report_counts_a_reversed_payment_for_nothing(books: Books) -> None:
    fee = await books.fee(await books.member("Ann"), "1000")
    await books.collect(fee, "400")
    await books.reverse("fee_collection", await books.collect(fee, "600"))

    async def report(s: Any) -> Any:
        today = date.today()
        await FeeReportService(s).materialize(period_start=today, period_end=today)
        rows = await s.execute(text("SELECT assessed_total, collected_total, outstanding_total "
                                    "FROM report_fee_collection_rows"))
        found = rows.all()
        await s.execute(text("DELETE FROM report_fee_collection_rows"))
        return found

    assert [tuple(r) for r in await books.run(report)] == [(1000, 400, 600)]


async def test_lists_say_what_was_reversed_and_what_is_waiting(books: Books) -> None:
    loan = await books.loan(amount="12000")
    first, second = await books.repay(loan, "100"), await books.repay(loan, "200")
    undone = await books.reverse("loan_repayment", second)
    request = await books.run(books.ask("loan_repayment", first))

    async def notes(s: Any, for_staff: bool) -> Any:
        rows = list(await s.scalars(select(LoanRepayment)))
        found = await ReversalService(s).notes("loan_repayment", rows, for_staff=for_staff)
        return {k: (n.status, n.other_id, n.reason, n.approval_request_id) for k, n in found.items()}

    assert await books.run(lambda s: notes(s, True)) == {
        first: ("pending", None, None, request),
        second: ("reversed", undone, "Entered twice", None),
        undone: ("reversal", second, "Entered twice", None),
    }
    assert await books.run(lambda s: notes(s, False)) == {
        second: ("reversed", undone, None, None), undone: ("reversal", second, None, None),
    }
    standing = await books.run(
        lambda s: LoanRepaymentReversalService(s).standing_repayments(loan.id))
    assert [r.id for r in standing] == [first]
    assert await books.all(select(LoanGuarantorLien)) == []
    assert len(await books.all(select(LoanInstallment))) == 12
