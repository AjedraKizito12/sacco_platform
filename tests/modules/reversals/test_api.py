"""Reversals over HTTP: who may do what, what is answered, and what each person sees."""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from tests.modules.reversals.scene import Books, count_entries
from tests.security.conftest import member_headers
from tests.security.staff_roles import Sacco, sacco


def _body(kind: str, transaction: uuid.UUID, **more: Any) -> dict[str, Any]:
    return {
        "kind": kind, "transaction_id": str(transaction), "reason": "Entered twice",
        "idempotency_key": f"rv-{uuid.uuid4()}", **more,
    }


async def _transactions(x: Sacco, who: uuid.UUID, account: uuid.UUID) -> list[dict[str, Any]]:
    r = await x.call(who, "GET", f"/savings/accounts/{account}/transactions")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.real_permissions
async def test_the_cashier_asks_and_the_manager_or_admin_approves(books: Books) -> None:
    ann = await books.member("Ann")
    one, two = await books.paid_in(ann, "500"), await books.paid_in(ann, "700")
    account = await books.account_of(ann)
    async with sacco(books.engine) as x:
        cashier, manager = await x.staff("Cashier"), await x.staff("Manager")
        officer, admin = await x.staff("Loan officer"), await x.staff(is_admin=True)
        both = await x.staff("Cashier", "Manager")

        for who in (manager, officer, admin):
            r = await x.call(who, "POST", "/reversals", _body("savings_transaction", one))
            assert r.status_code == 403, r.text
            assert "Ask to reverse a payment" in r.json()["detail"]

        r = await x.call(cashier, "POST", "/reversals", _body("savings_transaction", one))
        assert (r.status_code, r.json()["status"]) == (202, "pending"), r.text
        first = r.json()["approval_request_id"]
        listed = {t["id"]: t for t in await _transactions(x, officer, account)}
        assert listed[str(one)]["reversal"]["status"] == "pending"
        assert listed[str(one)]["reversal"]["reason"] is None
        assert (listed[str(one)]["can_reverse"], listed[str(two)]["can_reverse"]) == (False, True)

        for who in (cashier, officer):
            for verb, body in (("approve", {}), ("reject", {"reason": "No"})):
                r = await x.call(who, "POST", f"/approvals/{first}/{verb}", body)
                assert r.status_code == 403, r.text
        r = await x.call(manager, "POST", f"/approvals/{first}/approve", {})
        assert (r.status_code, r.json()["status"]) == (200, "executed"), r.text

        # Holding both roles doesn't let anyone approve their own.
        r = await x.call(both, "POST", "/reversals", _body("savings_transaction", two))
        second = r.json()["approval_request_id"]
        r = await x.call(both, "POST", f"/approvals/{second}/approve", {})
        assert r.status_code in (400, 409), r.text
        r = await x.call(admin, "POST", f"/approvals/{second}/approve", {})
        assert r.json()["status"] == "executed", r.text
    await books.assert_books_agree()


async def test_answers_when_it_cannot_be_done(books: Books) -> None:
    ann = await books.member("Ann")
    payment = await books.paid_in(ann, "500")
    async with sacco(books.engine) as x:
        cashier, manager = await x.staff("Cashier"), await x.staff("Manager")

        async def ask(**body: Any) -> tuple[int, Any]:
            r = await x.call(
                cashier, "POST", "/reversals", {**_body("savings_transaction", payment), **body})
            return r.status_code, r.json()

        count = await count_entries(books)
        assert (await ask(transaction_id=str(uuid.uuid4())))[0] == 404
        for bad in ({"kind": "journal"}, {"reason": ""}, {"reason": "     "}, {"reason": "x" * 501}):
            assert (await ask(**bad))[0] == 422, bad
        status, answer = await ask(idempotency_key="the-same-key")
        assert status == 202
        assert await ask(idempotency_key="the-same-key") == (202, answer)
        status, conflict = await ask(idempotency_key="the-same-key", reason="Another reason")
        assert (status, conflict["code"]) == (409, "idempotency_conflict")
        status, refused = await ask()
        assert (status, "already waiting" in refused["detail"]) == (409, True)

        # Spent in the meantime: the approver is told, and it stays waiting.
        await books.withdraw(ann, "200")
        request = answer["approval_request_id"]
        r = await x.call(manager, "POST", f"/approvals/{request}/approve", {})
        assert r.status_code == 400, r.text
        assert "only 300.00 is still free" in r.json()["detail"]
        r = await x.call(manager, "GET", f"/approvals/{request}")
        assert r.json()["status"] == "pending"
        assert await count_entries(books) == count + 1  # the withdrawal


@pytest.mark.real_permissions
async def test_raising_it_by_hand_gets_no_further(books: Books) -> None:
    """The admin's raise-any-request form follows the same rules."""
    payment = await books.paid_in(await books.member("Ann"), "500")
    async with sacco(books.engine) as x:
        admin = await x.staff("Cashier", is_admin=True)
        r = await x.call(admin, "POST", "/approvals", {
            "operation_type": "transactions.reverse", "payload": {"kind": "savings_transaction"},
            "required_approvals": 1,
        })
        assert r.status_code == 400, r.text
        r = await x.call(admin, "POST", "/approvals", {
            "operation_type": "transactions.reverse", "required_approvals": 1,
            "payload": {"kind": "savings_transaction", "transaction_id": str(payment), "reason": " "},
        })
        assert r.status_code == 400, r.text


async def test_members_see_both_entries_but_not_why_or_what_is_waiting(books: Books) -> None:
    ann = await books.member("Ann")
    await books.run(lambda s: s.execute(text("UPDATE members SET portal_enabled = true")))
    loan = await books.loan(amount="12000", borrower=ann)
    undone, waiting = await books.paid_in(ann, "500"), await books.paid_in(ann, "700")
    reversal = await books.reverse("savings_transaction", undone)
    await books.run(books.ask("savings_transaction", waiting))
    shares, purchase = await books.shares(ann, 2)
    await books.reverse("share_transaction", purchase)
    fee = await books.fee(ann, "100")
    await books.reverse("fee_collection", await books.collect(fee, "100"))
    await books.reverse("loan_repayment", await books.repay(loan, "100"))
    account = await books.account_of(ann)

    async with sacco(books.engine) as x:
        async def see(path: str) -> list[dict[str, Any]]:
            r = await x.c.get(path, headers=member_headers(ann))
            assert r.status_code == 200, r.text
            return r.json()

        savings = {t["id"]: t for t in await see(f"/member/savings/{account}/transactions")}
        assert savings[str(undone)]["reversal"]["status"] == "reversed"
        assert savings[str(undone)]["reversal"]["other_id"] == str(reversal)
        assert savings[str(reversal)]["reversal"]["status"] == "reversal"
        assert savings[str(waiting)]["reversal"] is None
        for t in savings.values():
            assert t["can_reverse"] is False
            assert not t["reversal"] or (
                t["reversal"]["reason"] is t["reversal"]["approval_request_id"] is None)
        r = await x.c.get(f"/member/loans/{loan.id}/statement", headers=member_headers(ann))
        assert [ln["line_type"] for ln in r.json()["lines"]][-2:] == [
            "repayment", "repayment_reversal"], r.text

        officer = await x.staff("Loan officer")
        r = await x.call(officer, "GET", f"/fees/assessments/{fee}")
        assert [(t["reversal"]["status"], t["reversal"]["reason"]) for t in r.json()["collections"]] == [
            ("reversed", "Entered twice"), ("reversal", "Entered twice")]
        r = await x.call(officer, "GET", f"/shares/accounts/{shares}/transactions")
        assert {t["reversal"]["status"] for t in r.json()} == {"reversed", "reversal"}
        r = await x.call(officer, "GET", f"/credit/loans/{loan.id}/repayments")
        assert [t["can_reverse"] for t in r.json()] == [False, False]
