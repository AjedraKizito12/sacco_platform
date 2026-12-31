"""A loan is paid out only when its guarantors accepted and can cover their pledges."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

import app.modules.savings.executors  # noqa: F401 — registers savings.withdraw
from app.modules.credit.models import (
    Loan,
    LoanApplication,
    LoanGuarantor,
    LoanGuarantorLien,
    LoanProduct,
)
from app.modules.credit.services.application import LoanApplicationService
from app.modules.credit.services.disbursement import LoanDisbursementService
from app.modules.credit.services.guarantor import GuarantorService
from app.modules.credit.services.product import LoanProductService
from app.modules.credit.services.repayment import LoanRepaymentService
from app.modules.ledger.models import JournalEntry
from app.modules.maker_checker.models.tenant import TenantApprovalAction, TenantApprovalRequest
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.models import Member
from app.modules.savings.models import SavingsAccount, SavingsTransaction
from app.modules.savings.service import SavingsService
from tests.modules.credit.test_service import (
    _cleanup,
    _new_session,
    _product_kwargs,
    _setup_disbursement_accounts,
)

STAFF = uuid.uuid4()
CHECKER = uuid.uuid4()


class Scene:
    """Real rows in the test database; every step commits in its own session."""

    def __init__(self, engine: AsyncEngine, accounts: dict[str, Any]) -> None:
        self.engine = engine
        self.accounts = accounts

    async def run(self, step: Any) -> Any:
        """Run ``step(session)`` and commit, or roll back and re-raise like a request does."""
        session = await _new_session(self.engine)
        try:
            result = await step(session)
            await session.commit()
            return result
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def member(self, name: str, savings: str | None = "0", status: str = "active") -> uuid.UUID:
        async def step(session: Any) -> uuid.UUID:
            member = Member(
                member_number=f"M-{uuid.uuid4().hex[:8]}", full_name=name,
                date_of_birth=date(1990, 1, 1), gender="female", status=status,
            )
            session.add(member)
            await session.flush()
            if savings is not None:
                account = SavingsAccount(
                    member_id=member.id,
                    savings_product_id=self.accounts["savings_product_id"],
                    product_name="Standard Savings",
                    interest_rate=Decimal("5"),
                    minimum_balance=Decimal("0"),
                    liability_account_id=self.accounts["savings_liability_id"],
                )
                session.add(account)
                await session.flush()
                if Decimal(savings):
                    await self._deposit(session, account.id, savings)
            return member.id

        return await self.run(step)

    async def _deposit(self, session: Any, account_id: uuid.UUID, amount: str) -> None:
        await SavingsService(session).deposit(
            savings_account_id=account_id, amount=Decimal(amount),
            payment_account_id=self.accounts["cash_account_id"],
            posted_by=STAFF, idempotency_key=f"dep-{uuid.uuid4()}",
        )

    async def deposit(self, member_id: uuid.UUID, amount: str) -> None:
        account_id = await self.account_of(member_id)
        await self.run(lambda s: self._deposit(s, account_id, amount))

    async def account_of(self, member_id: uuid.UUID) -> uuid.UUID:
        return await self.run(
            lambda s: s.scalar(
                select(SavingsAccount.id).where(SavingsAccount.member_id == member_id)
            )
        )

    async def free(self, member_id: uuid.UUID) -> Decimal:
        account_id = await self.account_of(member_id)
        return await self.run(lambda s: SavingsService(s).get_available_balance(account_id))

    async def withdraw(self, member_id: uuid.UUID, amount: str) -> None:
        account_id = await self.account_of(member_id)

        async def step(session: Any) -> None:
            request_id = await SavingsService(session).submit_withdrawal(
                savings_account_id=account_id, amount=Decimal(amount),
                payment_account_id=self.accounts["cash_account_id"],
                submitted_by=STAFF, idempotency_key=f"wd-{uuid.uuid4()}",
            )
            request = await ApprovalService(session).approve(
                request_id=request_id, actor_user_id=CHECKER
            )
            assert request.status == "executed", request.execution_result

        await self.run(step)

    async def application(
        self, required: int, amount: str = "100000", borrower: uuid.UUID | None = None
    ) -> LoanApplication:
        borrower_id = borrower or await self.member("Borrower")

        async def step(session: Any) -> LoanApplication:
            product = LoanProduct(
                name=f"Guaranteed {uuid.uuid4()}", interest_method="flat",
                annual_interest_rate=Decimal("12"), repayment_frequency="monthly",
                max_term_periods=24, min_amount=Decimal("1"), max_amount=Decimal("5000000"),
                required_approvals=1, required_guarantors=required,
                disbursement_destinations=["cash"], gl_principal_receivable_code="1300",
                gl_interest_receivable_code="1310", gl_interest_income_code="4100",
            )
            session.add(product)
            await session.flush()
            return await LoanApplicationService(session).submit(
                loan_product_id=product.id, member_id=borrower_id,
                requested_amount=Decimal(amount), requested_term_periods=12,
                disbursement_destination="cash",
                disbursement_account_id=self.accounts["cash_account_id"],
                submitted_by=STAFF, idempotency_key=f"app-{uuid.uuid4()}",
            )

        return await self.run(step)

    async def nominate(self, app: LoanApplication, *members: uuid.UUID) -> list[LoanGuarantor]:
        return await self.run(
            lambda s: GuarantorService(s).nominate(
                application_id=app.id, guarantor_member_ids=list(members), actor_id=STAFF
            )
        )

    async def accept(self, *guarantors: LoanGuarantor) -> None:
        for g in guarantors:
            await self.run(
                lambda s, g=g: GuarantorService(s).accept(
                    loan_guarantor_id=g.id, guarantor_member_id=g.guarantor_member_id
                )
            )

    async def decline(self, g: LoanGuarantor) -> None:
        await self.run(
            lambda s: GuarantorService(s).decline(
                loan_guarantor_id=g.id, guarantor_member_id=g.guarantor_member_id
            )
        )

    async def accepted(self, app: LoanApplication, *members: uuid.UUID) -> list[LoanGuarantor]:
        guarantors = await self.nominate(app, *members)
        await self.accept(*guarantors)
        return guarantors

    async def approve(self, app: LoanApplication) -> None:
        request = await self.run(
            lambda s: ApprovalService(s).approve(
                request_id=app.approval_request_id, actor_user_id=CHECKER
            )
        )
        assert request.status == "executed", request.execution_result

    async def mark_approved(self, app: LoanApplication) -> None:
        """An application approved before its guarantors were checked."""

        async def step(session: Any) -> None:
            row = await session.get(LoanApplication, app.id)
            row.status = "approved"
            row.approved_amount = row.requested_amount
            row.approved_term_periods = row.requested_term_periods

        await self.run(step)

    async def pay_out(self, app: LoanApplication) -> Loan:
        return await self.run(
            lambda s: LoanDisbursementService(s).disburse(
                loan_application_id=app.id, actor_id=STAFF, idempotency_key=f"pay-{app.id}"
            )
        )

    async def liens(self) -> list[LoanGuarantorLien]:
        return await self.run(
            lambda s: _all(s, select(LoanGuarantorLien).order_by(LoanGuarantorLien.id))
        )

    async def money_rows(self) -> tuple[int, int, int, int]:
        """Everything a payout writes: loans, ledger entries, savings rows, liens."""

        async def step(session: Any) -> tuple[int, ...]:
            return tuple(
                [
                    await session.scalar(select(func.count()).select_from(model))
                    for model in (Loan, JournalEntry, SavingsTransaction, LoanGuarantorLien)
                ]
            )

        return await self.run(step)

    async def assert_payout_refused(self, app: LoanApplication, match: str) -> None:
        before = await self.money_rows()
        with pytest.raises(ValueError, match=match):
            await self.pay_out(app)
        assert await self.money_rows() == before
        row = await self.run(lambda s: s.get(LoanApplication, app.id))
        assert row.status == "approved"

    async def assert_approval_refused(self, app: LoanApplication, match: str) -> None:
        with pytest.raises(ValueError, match=match):
            await self.approve(app)

        async def step(session: Any) -> tuple[Any, Any, int]:
            return (
                await session.get(TenantApprovalRequest, app.approval_request_id),
                await session.get(LoanApplication, app.id),
                await session.scalar(
                    select(func.count())
                    .select_from(TenantApprovalAction)
                    .where(TenantApprovalAction.approval_request_id == app.approval_request_id)
                ),
            )

        # Still waiting, so it can be approved once the guarantors are in order.
        request, row, actions = await self.run(step)
        assert (request.status, row.status, actions) == ("pending", "submitted", 0)


async def _all(session: Any, statement: Any) -> list[Any]:
    return list((await session.scalars(statement)).all())


@pytest_asyncio.fixture
async def scene(test_engine: AsyncEngine):
    # API tests leave their ledger accounts behind.
    await _cleanup(test_engine)
    accounts = await _setup_disbursement_accounts(test_engine)
    try:
        yield Scene(test_engine, accounts)
    finally:
        await _cleanup(test_engine)


# ── The rule, at approval and at payout ──────────────────────────────────────


@pytest.mark.asyncio
async def test_refused_when_nobody_was_nominated(scene: Scene) -> None:
    app = await scene.application(required=2)
    await scene.assert_approval_refused(app, "needs 2 guarantors.*0 nominated")
    await scene.mark_approved(app)
    await scene.assert_payout_refused(app, "needs 2 guarantors.*0 nominated")


@pytest.mark.asyncio
async def test_refused_while_a_guarantor_has_not_answered(scene: Scene) -> None:
    app = await scene.application(required=2)
    ann, ben = await scene.member("Ann", "90000"), await scene.member("Ben", "90000")
    first, _second = await scene.nominate(app, ann, ben)
    await scene.accept(first)
    await scene.assert_approval_refused(app, "Ben has not accepted")
    await scene.mark_approved(app)
    await scene.assert_payout_refused(app, "Ben has not accepted")


@pytest.mark.asyncio
async def test_refused_when_savings_are_too_small(scene: Scene) -> None:
    app = await scene.application(required=2)
    ann, ben = await scene.member("Ann", "90000"), await scene.member("Ben", "50000")
    await scene.accepted(app, ann, ben)
    await scene.withdraw(ben, "10000")
    short = r"Ben has 40,000\.00 free .* 50,000\.00"
    await scene.assert_approval_refused(app, short)
    await scene.mark_approved(app)
    await scene.assert_payout_refused(app, short)


@pytest.mark.asyncio
async def test_refused_when_savings_leave_between_approval_and_payout(scene: Scene) -> None:
    app = await scene.application(required=1)
    ann = await scene.member("Ann", "100000")
    await scene.accepted(app, ann)
    await scene.approve(app)
    await scene.withdraw(ann, "1")
    await scene.assert_payout_refused(app, r"Ann has 99,999\.00 free")

    await scene.deposit(ann, "1")
    assert (await scene.pay_out(app)).status == "disbursed"
    assert await scene.free(ann) == 0


@pytest.mark.asyncio
async def test_refused_when_a_guarantor_left_the_sacco(scene: Scene) -> None:
    app = await scene.application(required=1)
    ann = await scene.member("Ann", "100000")
    await scene.accepted(app, ann)
    await scene.approve(app)

    async def leave(session: Any) -> None:
        (await session.get(Member, ann)).status = "exited"

    await scene.run(leave)
    await scene.assert_payout_refused(app, "Ann is not an active member")


@pytest.mark.asyncio
async def test_savings_already_pledged_elsewhere_do_not_count(scene: Scene) -> None:
    ann = await scene.member("Ann", "150000")
    one, two = await scene.application(1), await scene.application(1)
    await scene.accepted(one, ann)
    await scene.accepted(two, ann)
    await scene.approve(one)
    await scene.pay_out(one)
    await scene.assert_approval_refused(two, r"Ann has 50,000\.00 free")


@pytest.mark.asyncio
async def test_a_product_without_guarantors_pays_out_as_before(scene: Scene) -> None:
    app = await scene.application(required=0)
    await scene.approve(app)
    assert (await scene.pay_out(app)).status == "disbursed"
    assert await scene.liens() == []


# ── Same savings, same moment ────────────────────────────────────────────────


async def _second_waits_then_fails(scene: Scene, first: Any, second: Any, match: str) -> None:
    """Hold ``first`` open, prove ``second`` waits for it, then let both finish."""
    session = await _new_session(scene.engine)
    waiting = None
    try:
        await first(session)
        waiting = asyncio.create_task(scene.run(second))
        await asyncio.sleep(0.5)
        assert not waiting.done(), "the second one did not wait for the first"
        await session.commit()
        with pytest.raises(ValueError, match=match):
            await asyncio.wait_for(waiting, 10)
    finally:
        await session.rollback()
        await session.close()
        if waiting is not None and not waiting.done():
            waiting.cancel()


def _payout(app: LoanApplication) -> Any:
    return lambda s: LoanDisbursementService(s).disburse(
        loan_application_id=app.id, actor_id=STAFF, idempotency_key=f"pay-{app.id}"
    )


@pytest.mark.asyncio
async def test_two_payouts_at_once_cannot_use_the_same_savings(scene: Scene) -> None:
    ann = await scene.member("Ann", "100000")
    one, two = await scene.application(1), await scene.application(1)
    for each in (one, two):
        await scene.accepted(each, ann)
        await scene.approve(each)

    await _second_waits_then_fails(scene, _payout(one), _payout(two), r"Ann has 0\.00 free")

    assert [lien.current_lien for lien in await scene.liens()] == [Decimal("100000")]
    assert await scene.free(ann) == 0


@pytest.mark.asyncio
async def test_a_repayment_from_savings_waits_for_the_payout(scene: Scene) -> None:
    """The guarantor repays their own loan from savings while pledging them."""
    ann = await scene.member("Ann", "100000")
    own = await scene.application(required=0, borrower=ann)
    await scene.approve(own)
    own_loan = await scene.pay_out(own)
    app = await scene.application(1)
    await scene.accepted(app, ann)
    await scene.approve(app)
    account_id = await scene.account_of(ann)

    def repay(session: Any) -> Any:
        return LoanRepaymentService(session).apply_repayment(
            loan_id=own_loan.id, amount=Decimal("500"),
            payment_account_id=scene.accounts["savings_liability_id"],
            posted_by=STAFF, idempotency_key="repay-own", savings_account_id=account_id,
        )

    await _second_waits_then_fails(scene, _payout(app), repay, "Insufficient available")


@pytest.mark.asyncio
async def test_two_members_guaranteeing_each_other_do_not_block_each_other(scene: Scene) -> None:
    """Each payout credits the savings of the other one's guarantor."""
    ann, ben = await scene.member("Ann", "100000"), await scene.member("Ben", "100000")
    for_ann = await scene.application(1, borrower=ann)
    for_ben = await scene.application(1, borrower=ben)
    await scene.accepted(for_ann, ben)
    await scene.accepted(for_ben, ann)

    async def into_savings(session: Any) -> None:
        await session.execute(
            text(
                "UPDATE loan_applications SET disbursement_destination = 'member_savings', "
                "disbursement_account_id = NULL"
            )
        )

    await scene.run(into_savings)
    for each in (for_ann, for_ben):
        await scene.approve(each)
    loans = await asyncio.wait_for(
        asyncio.gather(scene.pay_out(for_ann), scene.pay_out(for_ben)), 20
    )
    assert [loan.status for loan in loans] == ["disbursed", "disbursed"]


# ── Shares ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_three_shares_add_up_exactly(scene: Scene) -> None:
    app = await scene.application(required=3, amount="100000")
    members = [await scene.member(n, "33333.34") for n in ("Ann", "Ben", "Cat")]
    guarantors = await scene.accepted(app, *members)
    assert sum(g.guaranteed_amount for g in guarantors) == Decimal("100000")
    await scene.approve(app)
    loan = await scene.pay_out(app)

    liens = await scene.liens()
    assert sorted(lien.original_lien for lien in liens) == [
        Decimal("33333.33"), Decimal("33333.33"), Decimal("33333.34"),
    ]
    assert sum(lien.current_lien for lien in liens) == loan.principal_amount
    rows = await scene.run(lambda s: _all(s, select(LoanGuarantor)))
    pledged = {g.id: g.guaranteed_amount for g in rows}
    assert pledged == {lien.loan_guarantor_id: lien.original_lien for lien in liens}


# ── Nominating, accepting, replacing ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_declined_guarantor_can_be_replaced(scene: Scene) -> None:
    app = await scene.application(required=2)
    ann, ben, cat = [await scene.member(n, "50000") for n in ("Ann", "Ben", "Cat")]
    first, second = await scene.nominate(app, ann, ben)
    await scene.accept(first)
    await scene.decline(second)
    await scene.assert_approval_refused(app, "needs 2 guarantors.*1 nominated")

    with pytest.raises(ValueError, match="Ben already declined"):
        await scene.nominate(app, ben)
    (replacement,) = await scene.nominate(app, cat)
    with pytest.raises(ValueError, match="already has its 2 guarantors"):
        await scene.nominate(app, await scene.member("Dan", "50000"))
    await scene.accept(replacement)
    await scene.approve(app)
    await scene.pay_out(app)

    rows = await scene.run(lambda s: _all(s, select(LoanGuarantor)))
    assert {g.guarantor_member_id: g.status for g in rows} == {
        ann: "accepted", ben: "declined", cat: "accepted",
    }
    assert len(await scene.liens()) == 2
    audit = await scene.run(
        lambda s: _all(
            s,
            text("SELECT operation FROM audit_log WHERE record_id = :id ORDER BY occurred_at")
            .bindparams(id=second.id),
        )
    )
    assert [str(op).lower() for op in audit] == ["insert", "update"]


@pytest.mark.asyncio
async def test_no_new_guarantor_once_the_application_is_decided(scene: Scene) -> None:
    app = await scene.application(required=1)
    await scene.mark_approved(app)
    with pytest.raises(ValueError, match="already approved"):
        await scene.nominate(app, await scene.member("Ann", "100000"))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "suspended", "exited"])
async def test_a_guarantor_must_be_an_active_member(scene: Scene, status: str) -> None:
    app = await scene.application(required=1)
    with pytest.raises(ValueError, match="Ann is not an active member"):
        await scene.nominate(app, await scene.member("Ann", "100000", status=status))


@pytest.mark.asyncio
async def test_accepting_needs_enough_free_savings(scene: Scene) -> None:
    app = await scene.application(required=2)
    short, none = await scene.member("Ann", "49999"), await scene.member("Ben", None)
    first, second = await scene.nominate(app, short, none)
    with pytest.raises(ValueError, match=r"Ann has 49,999\.00 free .* 50,000\.00"):
        await scene.accept(first)
    with pytest.raises(ValueError, match="Ben has no savings account"):
        await scene.accept(second)
    await scene.deposit(short, "1")
    await scene.accept(first)


@pytest.mark.asyncio
async def test_staff_see_each_guarantor_and_what_is_missing(scene: Scene) -> None:
    app = await scene.application(required=3, amount="90000")
    ann, ben, cat = [await scene.member(n, "30000") for n in ("Ann", "Ben", "Cat")]
    first, second, third = await scene.nominate(app, ann, ben, cat)
    await scene.accept(first, second)
    await scene.decline(third)
    await scene.withdraw(ben, "1000")

    async def overview(session: Any) -> Any:
        return await GuarantorService(session).overview(
            await session.get(LoanApplication, app.id)
        )

    seen = await scene.run(overview)
    assert (seen.required, seen.open_places) == (3, 1)
    assert seen.reason == (
        "This loan needs 3 guarantors and has 2 nominated. "
        "Ben has 29,000.00 free in savings and must cover 30,000.00"
    )
    assert {
        g.name: (g.status, g.guaranteed_amount, g.covered, g.problem) for g in seen.guarantors
    } == {
        "Ann": ("accepted", Decimal("30000"), True, None),
        "Ben": (
            "accepted", Decimal("30000"), False,
            "Ben has 29,000.00 free in savings and must cover 30,000.00",
        ),
        "Cat": ("declined", Decimal("30000"), None, None),
    }

    await scene.run(
        lambda s: LoanApplicationService(s).withdraw(application_id=app.id, withdrawn_by=STAFF)
    )
    closed = await scene.run(overview)
    assert (closed.open_places, closed.reason) == (0, None)
    assert [g.covered for g in closed.guarantors] == [None, None, None]


# ── The number of guarantors on a product ────────────────────────────────────


@pytest.mark.asyncio
async def test_the_number_of_guarantors_is_set_on_the_product(scene: Scene) -> None:
    product = await scene.run(
        lambda s: LoanProductService(s).create(**_product_kwargs(required_guarantors=2))
    )
    assert product.required_guarantors == 2
    changed = await scene.run(
        lambda s: LoanProductService(s).update(
            product.id, required_guarantors=3, updated_by=STAFF
        )
    )
    assert changed.required_guarantors == 3
    with pytest.raises(ValueError, match="required_guarantors must be >= 0"):
        await scene.run(
            lambda s: LoanProductService(s).create(**_product_kwargs(required_guarantors=-1))
        )


@pytest.mark.asyncio
async def test_the_number_cannot_change_under_an_open_application(scene: Scene) -> None:
    app = await scene.application(required=1)

    def change(session: Any) -> Any:
        return LoanProductService(session).update(
            app.loan_product_id, required_guarantors=2, updated_by=STAFF
        )

    with pytest.raises(ValueError, match="1 application"):
        await scene.run(change)
    await scene.run(
        lambda s: LoanProductService(s).update(
            app.loan_product_id, required_guarantors=1, name="Renamed", updated_by=STAFF
        )
    )
    await scene.run(
        lambda s: LoanApplicationService(s).withdraw(application_id=app.id, withdrawn_by=STAFF)
    )
    assert (await scene.run(change)).required_guarantors == 2


# ── A guarantor who leaves after approval ────────────────────────────────────


@pytest.mark.asyncio
async def test_an_approved_application_can_be_cancelled_when_a_guarantor_leaves(
    scene: Scene,
) -> None:
    """Nobody can replace a guarantor after approval, so there must be a way out."""
    app = await scene.application(required=1, amount="1000")
    ann = await scene.member("Ann", "1000")
    await scene.accepted(app, ann)
    await scene.approve(app)

    async def leave(session: Any) -> None:
        (await session.get(Member, ann)).status = "exited"

    await scene.run(leave)
    await scene.assert_payout_refused(app, "Ann is not an active member")
    before = await scene.money_rows()

    def cancel(reason: str) -> Any:
        return lambda s: LoanApplicationService(s).cancel(
            application_id=app.id, cancelled_by=STAFF, reason=reason
        )

    with pytest.raises(ValueError, match="reason"):
        await scene.run(cancel("  "))
    cancelled = await scene.run(cancel("Ann left the SACCO"))
    assert (cancelled.status, cancelled.rejection_reason) == ("cancelled", "Ann left the SACCO")
    assert await scene.money_rows() == before
    with pytest.raises(ValueError, match="'cancelled'"):
        await scene.pay_out(app)
    # The product's guarantor number is free to change again.
    product = await scene.run(
        lambda s: LoanProductService(s).update(
            app.loan_product_id, required_guarantors=2, updated_by=STAFF
        )
    )
    assert product.required_guarantors == 2


@pytest.mark.asyncio
async def test_only_an_approved_unpaid_application_can_be_cancelled(scene: Scene) -> None:
    app = await scene.application(required=0, amount="1000")

    def cancel(session: Any) -> Any:
        return LoanApplicationService(session).cancel(
            application_id=app.id, cancelled_by=STAFF, reason="Changed their mind"
        )

    with pytest.raises(ValueError, match="'submitted'"):
        await scene.run(cancel)
    await scene.approve(app)
    await scene.pay_out(app)
    with pytest.raises(ValueError, match="'disbursed'"):
        await scene.run(cancel)


@pytest.mark.asyncio
async def test_cancelling_and_paying_out_together_leaves_one_result(scene: Scene) -> None:
    app = await scene.application(required=0, amount="1000")
    await scene.approve(app)
    results = await asyncio.gather(
        scene.pay_out(app),
        scene.run(
            lambda s: LoanApplicationService(s).cancel(
                application_id=app.id, cancelled_by=STAFF, reason="Changed their mind"
            )
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ValueError) for r in results) == 1, results
    row = await scene.run(lambda s: s.get(LoanApplication, app.id))
    paid = not isinstance(results[0], BaseException)
    assert row.status == ("disbursed" if paid else "cancelled")
    assert (await scene.money_rows())[0] == int(paid)
