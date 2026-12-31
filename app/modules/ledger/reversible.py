"""What the savings, shares, fees and credit modules share about reversals.

Each owning service offers two methods, used only by app/modules/reversals:

``check_reversal(id)``  locks the row that owns the transaction (account, fee, loan),
                        then raises CannotReverse or returns a Reversible.
``reverse(id, ...)``    checks again and posts the opposite entry and its effects.

Pure: no database, no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from app.modules.maker_checker.registry import ExecutionBlocked

if TYPE_CHECKING:
    import uuid
    from datetime import datetime
    from decimal import Decimal

ReversalKind = Literal[
    "savings_transaction", "share_transaction", "fee_collection", "loan_repayment"
]


class CannotReverse(ExecutionBlocked):
    """The reversal isn't possible as things stand. The message is for staff.

    Raised before anything is written, so a waiting request stays pending and can be
    approved once the reason is gone, or refused.
    """


class NothingToReverse(CannotReverse):
    """No such transaction (HTTP 404)."""

    def __init__(self) -> None:
        super().__init__("Transaction not found")


@dataclass(frozen=True)
class Reversible:
    """A transaction that can be reversed now."""

    transaction_id: uuid.UUID
    journal_entry_id: uuid.UUID
    # None for a fee that isn't charged to a member.
    member_id: uuid.UUID | None
    amount: Decimal
    # "Savings deposit", for the approver.
    label: str
    posted_at: datetime


@dataclass(frozen=True)
class Reversal:
    """What was posted to take a transaction back."""

    transaction_id: uuid.UUID
    journal_entry_id: uuid.UUID
