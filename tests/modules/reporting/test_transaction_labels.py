"""Printed statements show plain transaction names, and every code has one."""
from __future__ import annotations

import re

from app.modules.reporting._base import transaction_label
from app.modules.savings.models import SavingsTransaction


def test_every_savings_transaction_type_has_a_plain_name() -> None:
    check = next(
        str(c.sqltext)
        for c in SavingsTransaction.__table__.constraints
        if c.name == "ck_savtx_transaction_type"
    )
    codes = re.findall(r"'(\w+)'", check)
    assert len(codes) == 6
    for code in codes:
        assert transaction_label(code) != code


def test_an_unknown_code_is_shown_as_it_came() -> None:
    assert transaction_label("SOMETHING_NEW") == "SOMETHING_NEW"
