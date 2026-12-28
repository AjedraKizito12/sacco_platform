"""Member receipts: money movement -> outbox -> notification -> (fake) email."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.notifications.models import TenantNotificationEvent
from app.core.notifications.renderer import render
from app.core.notifications.seed_templates import DEFAULT_TEMPLATES, seed_default_templates
from app.core.outbox.models import TenantOutboxEvent
from app.modules.maker_checker.service import ApprovalService
from app.modules.members.models import Member
from app.modules.members.receipts import _consume_for_tenant, _format_amount
from app.modules.savings.models import SavingsAccount
from app.modules.savings.service import SavingsService
from tests.modules.credit import test_service as credit_helpers
from tests.modules.savings import test_service as savings_helpers

SCHEMA = "tenant_test"
_TYPES = "('LoanRepaymentPosted','SavingsDepositPosted','SavingsWithdrawalPosted')"


@pytest.fixture(autouse=True)
async def _clean(test_engine: AsyncEngine):  # noqa: ANN201
    async def wipe() -> None:
        async with async_sessionmaker(test_engine)() as s:
            await s.execute(text(f"SET search_path TO {SCHEMA}, platform"))
            await s.execute(text("DELETE FROM tenant_test.notification_deliveries"))
            await s.execute(text("DELETE FROM tenant_test.notification_events"))
            await s.execute(
                text("DELETE FROM processed_events WHERE consumer_name = 'notifications.receipt_consumer'")
            )
            await s.execute(text(f"DELETE FROM outbox_events WHERE event_type IN {_TYPES}"))  # noqa: S608
            await s.commit()

    await wipe()
    async with async_sessionmaker(test_engine)() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        await seed_default_templates(s)
        await s.commit()
    yield
    await wipe()


async def _events(engine: AsyncEngine) -> list[TenantNotificationEvent]:
    """Receipt events only (approvals publish notices of their own)."""
    async with async_sessionmaker(engine)() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        return list(await s.scalars(
            select(TenantNotificationEvent).where(
                TenantNotificationEvent.event_code.like("%_receipt")
            )
        ))


async def _savings_account(engine: AsyncEngine, email: str | None) -> tuple[uuid.UUID, uuid.UUID]:
    """Returns (cash GL id, savings account id)."""
    cash, liability = await savings_helpers._setup_gl_accounts(engine)
    product = await savings_helpers._setup_product(engine, liability)
    account_id = await savings_helpers._setup_account(engine, product)
    session = await savings_helpers._new_session(engine)
    async with session:
        account = await session.get_one(SavingsAccount, account_id)
        member = await session.get_one(Member, account.member_id)
        member.email = email
        await session.commit()
    return cash, account_id


async def _deposit(engine: AsyncEngine, cash: uuid.UUID, account: uuid.UUID, key: str = "rcpt-dep") -> None:
    session = await savings_helpers._new_session(engine)
    async with session:
        await SavingsService(session).deposit(
            savings_account_id=account, amount=Decimal("50000.00"),
            payment_account_id=cash, posted_by=uuid.uuid4(), idempotency_key=key,
        )
        await session.commit()


def test_format_amount() -> None:
    assert _format_amount("50000.0000") == "50,000"
    assert _format_amount("1234.50") == "1,234.50"


async def test_deposit_and_withdrawal_receipts(test_engine: AsyncEngine) -> None:
    try:
        cash, account = await _savings_account(test_engine, "ada@example.test")
        await _deposit(test_engine, cash, account)
        await _deposit(test_engine, cash, account)  # idempotent replay: no second receipt
        session = await savings_helpers._new_session(test_engine)
        async with session:
            request_id = await SavingsService(session).submit_withdrawal(
                savings_account_id=account, amount=Decimal("20000"),
                payment_account_id=cash, submitted_by=uuid.uuid4(), idempotency_key="rcpt-wd",
            )
            await session.commit()
        # Requested but not approved: no money moved, so only the deposit so far.
        assert await _consume_for_tenant(test_engine, SCHEMA) == 1
        session = await savings_helpers._new_session(test_engine)
        async with session:
            await ApprovalService(session).approve(request_id=request_id, actor_user_id=uuid.uuid4())
            await session.commit()
        assert await _consume_for_tenant(test_engine, SCHEMA) == 1
        assert await _consume_for_tenant(test_engine, SCHEMA) == 0

        by_code = {e.event_code: e for e in await _events(test_engine)}
        assert set(by_code) == {"savings_deposit_receipt", "savings_withdrawal_receipt"}
        deposit = by_code["savings_deposit_receipt"]
        assert deposit.recipient_email == "ada@example.test"
        assert deposit.channels == ["email", "in_app"]
        assert deposit.context["amount"] == "50,000"
        assert by_code["savings_withdrawal_receipt"].context["amount"] == "20,000"
        assert str(account) not in str(deposit.context)
    finally:
        await savings_helpers._cleanup(test_engine)


async def test_member_without_email_gets_in_app_only(test_engine: AsyncEngine) -> None:
    try:
        cash, account = await _savings_account(test_engine, None)
        await _deposit(test_engine, cash, account)
        await _consume_for_tenant(test_engine, SCHEMA)
        (event,) = await _events(test_engine)
        assert (event.channels, event.recipient_email) == (["in_app"], None)
    finally:
        await savings_helpers._cleanup(test_engine)


async def test_receipt_failure_leaves_the_deposit_committed(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.notifications.service import NotificationService

    async def boom(*_: object, **__: object) -> None:
        raise RuntimeError("notifications are down")

    try:
        cash, account = await _savings_account(test_engine, "ada@example.test")
        with monkeypatch.context() as m:
            m.setattr(NotificationService, "publish", boom)
            await _deposit(test_engine, cash, account)
            assert await _consume_for_tenant(test_engine, SCHEMA) == 0
        session = await savings_helpers._new_session(test_engine)
        async with session:
            assert await SavingsService(session).get_balance(account) == Decimal("50000")
        # Left unprocessed, so the receipt is produced once things recover.
        assert await _consume_for_tenant(test_engine, SCHEMA) == 1
    finally:
        await savings_helpers._cleanup(test_engine)


async def test_loan_repayment_receipt_masks_the_reference(test_engine: AsyncEngine) -> None:
    from app.modules.credit.services.repayment import LoanRepaymentService

    try:
        accounts = await credit_helpers._setup_disbursement_accounts(test_engine)
        loan = await credit_helpers._make_disbursed_loan(test_engine, accounts, "reducing_balance")
        session = await credit_helpers._new_session(test_engine)
        async with session:
            member = await session.get(Member, loan.member_id)
            if member is None:
                member = Member(
                    id=loan.member_id, member_number=f"M-{uuid.uuid4().hex[:8]}",
                    full_name="Borrower", date_of_birth=datetime(1990, 1, 1).date(),
                    gender="female", status="active",
                )
                session.add(member)
            member.email = "borrower@example.test"
            await LoanRepaymentService(session).apply_repayment(
                loan_id=loan.id, amount=Decimal("100.00"),
                payment_account_id=accounts["disbursement_account"],
                posted_by=accounts["actor"], idempotency_key=f"rpy-{uuid.uuid4()}",
            )
            await session.commit()
        await _consume_for_tenant(test_engine, SCHEMA)
        (event,) = await _events(test_engine)
        assert event.event_code == "loan_repayment_receipt"
        assert event.context["loan_ending"] == loan.loan_reference[-4:]
        assert loan.loan_reference not in str(event.context)
        body = next(
            t["body_text"] for t in DEFAULT_TEMPLATES
            if t["code"] == "loan_repayment_receipt" and t["channel"] == "email"
        )
        assert "Amount: UGX 100\n" in render(body, event.context, html=False)
    finally:
        await credit_helpers._cleanup(test_engine)


async def test_repayments_from_before_receipts_existed_are_ignored(test_engine: AsyncEngine) -> None:
    """Old LoanRepaymentPosted rows (no member_id) must not become receipts."""
    async with async_sessionmaker(test_engine)() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        s.add(TenantOutboxEvent(
            aggregate_type="loan", aggregate_id=uuid.uuid4(), event_type="LoanRepaymentPosted",
            payload={"repayment_id": str(uuid.uuid4()), "loan_id": str(uuid.uuid4()), "amount": "10"},
            occurred_at=datetime.now(UTC),
        ))
        await s.commit()
    assert await _consume_for_tenant(test_engine, SCHEMA) == 0
    assert await _events(test_engine) == []
