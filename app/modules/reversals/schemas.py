from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.modules.ledger.reversible import ReversalKind


class ReversalIn(BaseModel):
    kind: ReversalKind
    transaction_id: uuid.UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
    idempotency_key: str = Field(..., min_length=1, max_length=200)


class ReversalRequestOut(BaseModel):
    approval_request_id: uuid.UUID
    status: str


class ReversalNote(BaseModel):
    """What a transaction in a list says about reversing it."""

    # pending: a request is waiting. reversed: taken back by ``other_id``.
    # reversal: takes back ``other_id``.
    status: Literal["pending", "reversed", "reversal"]
    other_id: uuid.UUID | None = None
    at: datetime | None = None
    # For staff only.
    reason: str | None = None
    approval_request_id: uuid.UUID | None = None


class ReversalFields(BaseModel):
    """Mixed into the transaction schemas of savings, shares, fees and loans."""

    reversal: ReversalNote | None = None
    # Whether to offer it at all. Whether it can be done now (enough money left,
    # shares still held) is judged when it is asked for.
    can_reverse: bool = False
