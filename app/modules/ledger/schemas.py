from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from app.modules.ledger.account_rules import AccountPurpose, AccountUse, usable_for

AccountType = Literal["asset", "liability", "equity", "income", "expense"]


# ── Request schemas ───────────────────────────────────────────────────────────

class AccountIn(BaseModel):
    # Leave out: the system assigns the next free code.
    code: str | None = Field(default=None, min_length=1, max_length=20)
    name: str = Field(..., min_length=1, max_length=200)
    account_type: AccountType
    purpose: AccountPurpose | None = None
    parent_id: uuid.UUID | None = None
    description: str | None = None


class JournalLineIn(BaseModel):
    account_id: uuid.UUID
    debit_amount: Decimal = Decimal("0")
    credit_amount: Decimal = Decimal("0")
    description: str | None = None


class ManualGLSubmitIn(BaseModel):
    # Leave out: the system assigns the next journal number.
    reference: str | None = Field(default=None, min_length=1, max_length=100)
    description: str = Field(..., min_length=1)
    idempotency_key: str = Field(..., min_length=1, max_length=200)
    lines: list[JournalLineIn] = Field(..., min_length=2)


# ── Response schemas ──────────────────────────────────────────────────────────

class AccountOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    account_type: str
    purpose: str | None
    parent_id: uuid.UUID | None
    is_active: bool
    description: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def usable_for(self) -> list[AccountUse]:
        """The places that accept this account; pickers filter on it."""
        return usable_for(account_type=self.account_type, purpose=self.purpose)


class AccountWithBalanceOut(AccountOut):
    balance: Decimal


class JournalLineOut(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    debit_amount: Decimal
    credit_amount: Decimal
    description: str | None

    model_config = {"from_attributes": True}


class JournalEntryOut(BaseModel):
    id: uuid.UUID
    reference: str
    description: str
    posted_by: uuid.UUID
    posted_at: datetime
    idempotency_key: str
    reversal_of_id: uuid.UUID | None = None
    reversal_reason: str | None = None
    # The entry that took this one back, if any.
    reversed_by_id: uuid.UUID | None = None
    lines: list[JournalLineOut] = []

    model_config = {"from_attributes": True}


class ManualGLSubmitOut(BaseModel):
    approval_request_id: uuid.UUID
    reference: str
    status: str
