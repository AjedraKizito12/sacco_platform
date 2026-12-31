from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException

from app.core.db import TenantDB
from app.modules.iam.dependencies import Staff, needs
from app.modules.iam.permissions import ACCOUNT_LIST
from app.modules.ledger.models import JournalEntry
from app.modules.ledger.schemas import (
    AccountIn,
    AccountOut,
    AccountWithBalanceOut,
    JournalEntryOut,
    ManualGLSubmitIn,
    ManualGLSubmitOut,
)
from app.modules.ledger.service import LedgerService

router = APIRouter(prefix="/ledger", tags=["ledger"])

Session = TenantDB


# ── Chart of Accounts ─────────────────────────────────────────────────────────


@router.post("/accounts", response_model=AccountOut, status_code=201)
async def create_account(
    body: AccountIn, session: Session, user: Annotated[Staff, needs("ledger.manage_accounts")]
) -> AccountOut:
    svc = LedgerService(session)
    try:
        account = await svc.create_account(
            code=body.code,
            name=body.name,
            account_type=body.account_type,
            created_by=user.id,
            parent_id=body.parent_id,
            purpose=body.purpose,
            description=body.description,
        )
    except ValueError as exc:
        if "already exists" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AccountOut.model_validate(account)


@router.get("/accounts", response_model=list[AccountOut])
async def list_accounts(
    session: Session, user: Annotated[Staff, needs(*ACCOUNT_LIST)], include_inactive: bool = False
) -> list[AccountOut]:
    svc = LedgerService(session)
    accounts = await svc.list_accounts(include_inactive=include_inactive)
    return [AccountOut.model_validate(a) for a in accounts]


@router.get("/accounts/{account_id}", response_model=AccountWithBalanceOut)
async def get_account(
    account_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("ledger.view")]
) -> AccountWithBalanceOut:
    svc = LedgerService(session)
    try:
        account = await svc.get_account(account_id)
        balance = await svc.get_account_balance(account_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    account_dict = AccountOut.model_validate(account).model_dump()
    account_dict["balance"] = balance
    return AccountWithBalanceOut.model_validate(account_dict)


# ── Journal Entries ───────────────────────────────────────────────────────────


@router.post("/journal-entries/submit", response_model=ManualGLSubmitOut, status_code=202)
async def submit_manual_entry(
    body: ManualGLSubmitIn, session: Session, user: Annotated[Staff, needs("ledger.journal_request")]
) -> ManualGLSubmitOut:
    svc = LedgerService(session)
    lines = [
        {
            "account_id": str(ln.account_id),
            "debit_amount": str(ln.debit_amount),
            "credit_amount": str(ln.credit_amount),
            "description": ln.description,
        }
        for ln in body.lines
    ]
    try:
        approval_id, reference = await svc.submit_manual_entry(
            reference=body.reference,
            description=body.description,
            submitted_by=user.id,
            idempotency_key=body.idempotency_key,
            lines=lines,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ManualGLSubmitOut(
        approval_request_id=approval_id, reference=reference, status="pending"
    )


async def _entries_out(svc: LedgerService, entries: list[JournalEntry]) -> list[JournalEntryOut]:
    reversed_by = {
        link.reversal_of_id: link.id for link in await svc.reversal_links(e.id for e in entries)
    }
    out = [JournalEntryOut.model_validate(e) for e in entries]
    for entry in out:
        entry.reversed_by_id = reversed_by.get(entry.id)
    return out


@router.get("/journal-entries", response_model=list[JournalEntryOut])
async def list_journal_entries(
    session: Session, user: Annotated[Staff, needs("ledger.view")]
) -> list[JournalEntryOut]:
    svc = LedgerService(session)
    return await _entries_out(svc, await svc.list_journal_entries())


@router.get("/journal-entries/{entry_id}", response_model=JournalEntryOut)
async def get_journal_entry(
    entry_id: uuid.UUID, session: Session, user: Annotated[Staff, needs("ledger.view")]
) -> JournalEntryOut:
    svc = LedgerService(session)
    try:
        entry = await svc.get_journal_entry(entry_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return (await _entries_out(svc, [entry]))[0]
