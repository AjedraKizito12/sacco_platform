"""Refusing an idempotency key that comes back with different details.

A retry repeats the original request exactly, so it may return the original
result. The same key with another amount or account is a different transaction:
answering it with the old result would tell the user something was recorded when
it was not.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

_MONEY_PLACES = Decimal("0.0001")  # money columns are NUMERIC(19, 4)


class IdempotencyConflict(Exception):
    """The key was already used for a different transaction (HTTP 409).

    Deliberately not a ValueError: routers turn those into 400/404.
    """

    code = "idempotency_conflict"

    def __init__(self) -> None:
        super().__init__(
            "This form already recorded a different transaction. "
            "Check the list of transactions before entering a new one."
        )


def _normalise(value: Any) -> Any:
    if isinstance(value, Decimal):
        return value.quantize(_MONEY_PLACES)
    return value


def ensure_same_request(*pairs: tuple[Any, Any]) -> None:
    """Raise unless every (recorded, requested) pair is equal."""
    if any(_normalise(recorded) != _normalise(requested) for recorded, requested in pairs):
        raise IdempotencyConflict
