"""A reused idempotency key must repeat the original request exactly."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.idempotency import IdempotencyConflict, ensure_same_request


def test_equal_details_pass_whatever_the_decimal_scale() -> None:
    ensure_same_request((Decimal("10.0000"), Decimal("10")), ("a", "a"))


def test_any_difference_is_a_conflict() -> None:
    with pytest.raises(IdempotencyConflict):
        ensure_same_request(("a", "a"), (Decimal("10"), Decimal("10.01")))
