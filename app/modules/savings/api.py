from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import TenantDB
from app.modules.iam.dependencies import CurrentMember, Staff, needs
from app.modules.reversals.service import ReversalService
from app.modules.savings.models import SavingsTransaction
from app.modules.savings.schemas import (
    DepositIn,
    MemberSavingsAccountOut,
    OpenAccountIn,
    SavingsAccountOut,
    SavingsAccountWithBalanceOut,
    SavingsProductIn,
    SavingsProductOut,
    SavingsTransactionOut,
    WithdrawalOut,
    WithdrawIn,
)
from app.modules.savings.service import REVERSIBLE_TYPES, SavingsService

router = APIRouter(prefix="/savings", tags=["savings"])
# Member self-service savings (read-only; scoped to the current member).
member_router = APIRouter(prefix="/member/savings", tags=["member-savings"])

Session = TenantDB


async def _transactions_out(
    session: AsyncSession, txns: list[SavingsTransaction], *, staff: bool
) -> list[SavingsTransactionOut]:
    notes = await ReversalService(session).notes("savings_transaction", txns, for_staff=staff)
    out = [SavingsTransactionOut.model_validate(t) for t in txns]
    for t in out:
        t.reversal = notes.get(t.id)
        t.can_reverse = (
            staff and t.reversal is None and t.transaction_type in REVERSIBLE_TYPES
        )
    return out


@member_router.get("", response_model=list[MemberSavingsAccountOut])
async def member_savings(
    session: Session, member: CurrentMember
) -> list[MemberSavingsAccountOut]:
    """List the current member's own savings accounts with derived balances."""
    svc = SavingsService(session)
    rows = await svc.list_accounts_with_balances(member_id=member.id)
    out: list[MemberSavingsAccountOut] = []
    for account, balance, available in rows:
        account_dict = SavingsAccountOut.model_validate(account).model_dump()
        account_dict["balance"] = balance
        account_dict["available_balance"] = available
        out.append(MemberSavingsAccountOut.model_validate(account_dict))
    return out


@member_router.get(
    "/{account_id}/transactions", response_model=list[SavingsTransactionOut]
)
async def member_savings_transactions(
    account_id: uuid.UUID, session: Session, member: CurrentMember
) -> list[SavingsTransactionOut]:
    """List transactions for one of the member's own accounts (404 if not theirs)."""
    svc = SavingsService(session)
    try:
        account = await svc.get_account(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Savings account not found") from exc
    if account.member_id != member.id:
        raise HTTPException(status_code=404, detail="Savings account not found")
    return await _transactions_out(session, await svc.list_transactions(account_id), staff=False)


# ── Savings Products ──────────────────────────────────────────────────────────


@router.post("/products", response_model=SavingsProductOut, status_code=201)
async def create_product(
    body: SavingsProductIn, session: Session, user: Annotated[Staff, needs("savings.manage_products")]
) -> SavingsProductOut:
    svc = SavingsService(session)
    try:
        product = await svc.create_product(
            name=body.name,
            interest_rate=body.interest_rate,
            liability_account_id=body.liability_account_id,
            minimum_balance=body.minimum_balance,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SavingsProductOut.model_validate(product)


@router.get("/products", response_model=list[SavingsProductOut])
async def list_products(
    session: Session, user: Annotated[Staff, needs("savings.view")], include_inactive: bool = False
) -> list[SavingsProductOut]:
    svc = SavingsService(session)
    products = await svc.list_products(include_inactive=include_inactive)
    return [SavingsProductOut.model_validate(p) for p in products]


@router.get("/products/{product_id}", response_model=SavingsProductOut)
async def get_product(
    product_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("savings.view")]
) -> SavingsProductOut:
    svc = SavingsService(session)
    try:
        product = await svc.get_product(product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SavingsProductOut.model_validate(product)


# ── Savings Accounts ──────────────────────────────────────────────────────────


@router.post("/accounts", response_model=SavingsAccountOut, status_code=201)
async def open_account(
    body: OpenAccountIn, session: Session, user: Annotated[Staff, needs("savings.open_account")]
) -> SavingsAccountOut:
    svc = SavingsService(session)
    try:
        account = await svc.open_account(
            member_id=body.member_id,
            savings_product_id=body.savings_product_id,
        )
    except ValueError as exc:
        if "already exists" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SavingsAccountOut.model_validate(account)


@router.get("/accounts", response_model=list[SavingsAccountOut])
async def list_accounts(
    session: Session,
    user: Annotated[Staff, needs("savings.view")],
    member_id: uuid.UUID | None = None,
) -> list[SavingsAccountOut]:
    svc = SavingsService(session)
    accounts = await svc.list_accounts(member_id=member_id)
    return [SavingsAccountOut.model_validate(a) for a in accounts]


@router.get("/accounts/{account_id}", response_model=SavingsAccountWithBalanceOut)
async def get_account(
    account_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("savings.view")]
) -> SavingsAccountWithBalanceOut:
    svc = SavingsService(session)
    try:
        account = await svc.get_account(account_id)
        balance = await svc.get_balance(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    account_dict = SavingsAccountOut.model_validate(account).model_dump()
    account_dict["balance"] = balance
    return SavingsAccountWithBalanceOut.model_validate(account_dict)


@router.get(
    "/accounts/{account_id}/transactions",
    response_model=list[SavingsTransactionOut],
)
async def list_transactions(
    account_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("savings.view")]
) -> list[SavingsTransactionOut]:
    svc = SavingsService(session)
    try:
        txns = await svc.list_transactions(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return await _transactions_out(session, txns, staff=True)


@router.post(
    "/accounts/{account_id}/deposit",
    response_model=SavingsTransactionOut,
    status_code=201,
)
async def deposit(
    account_id: uuid.UUID,
    body: DepositIn,
    session: Session,
    user: Annotated[Staff, needs("savings.deposit")],
) -> SavingsTransactionOut:
    svc = SavingsService(session)
    try:
        txn = await svc.deposit(
            savings_account_id=account_id,
            amount=body.amount,
            payment_account_id=body.payment_account_id,
            posted_by=user.id,
            idempotency_key=body.idempotency_key,
            narration=body.narration,
        )
    except ValueError as exc:
        if "not found" in str(exc):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SavingsTransactionOut.model_validate(txn)


@router.post(
    "/accounts/{account_id}/withdraw",
    response_model=WithdrawalOut,
    status_code=202,
)
async def submit_withdrawal(
    account_id: uuid.UUID,
    body: WithdrawIn,
    session: Session,
    user: Annotated[Staff, needs("savings.withdraw_request")],
) -> WithdrawalOut:
    svc = SavingsService(session)
    try:
        approval_id = await svc.submit_withdrawal(
            savings_account_id=account_id,
            amount=body.amount,
            payment_account_id=body.payment_account_id,
            submitted_by=user.id,
            idempotency_key=body.idempotency_key,
            narration=body.narration,
        )
    except ValueError as exc:
        if "not found" in str(exc):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return WithdrawalOut(approval_request_id=approval_id, status="pending")
