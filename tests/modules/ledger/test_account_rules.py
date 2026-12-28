"""Which accounts a form may use, and system-assigned account codes (pure)."""
from __future__ import annotations

from typing import get_args

import pytest

from app.modules.ledger.account_rules import (
    ACCOUNT_USES,
    PURPOSE_TYPES,
    AccountPurpose,
    AccountUse,
    is_usable,
    usable_for,
)
from app.modules.ledger.models import ChartOfAccount
from app.modules.ledger.numbering import next_account_code
from app.platform_.seeds.chart_of_accounts import CHART_OF_ACCOUNTS


def test_rules_cover_every_purpose_and_use():
    assert set(PURPOSE_TYPES) == set(get_args(AccountPurpose))
    assert set(ACCOUNT_USES) == set(get_args(AccountUse))
    check = next(
        str(c.sqltext) for c in ChartOfAccount.__table__.constraints if c.name == "ck_coa_purpose"
    )
    assert all(f"'{p}'" in check for p in PURPOSE_TYPES)


def test_standard_chart_gives_every_form_an_account():
    for account in CHART_OF_ACCOUNTS:
        assert account["account_type"] in PURPOSE_TYPES[account["purpose"]], account["code"]
    codes = {
        use: [
            a["code"]
            for a in CHART_OF_ACCOUNTS
            if is_usable(use, account_type=a["account_type"], purpose=a["purpose"])
        ]
        for use in ACCOUNT_USES
    }
    assert codes["cash_payment"] == ["1000"]
    assert codes["loan_loss_expense"] == ["5200"]
    assert codes["savings_liability"] == ["2000", "2100"]
    assert all(codes.values()), codes


def test_account_without_a_purpose_is_judged_on_its_type():
    assert "cash_payment" in usable_for(account_type="asset", purpose=None)
    assert "cash_payment" not in usable_for(account_type="liability", purpose=None)
    assert "cash_payment" not in usable_for(account_type="asset", purpose="loan_receivable")


@pytest.mark.parametrize(
    ("account_type", "parent", "taken", "expected"),
    [
        ("asset", None, set(), "1000"),
        ("asset", None, {"1000", "1100", "1200", "1300"}, "1400"),
        ("expense", None, {"5000"}, "5100"),
        ("asset", None, {str(n) for n in range(1000, 2000, 100)}, "1010"),
        ("asset", "1000", {"1000", "1010"}, "1020"),
        ("asset", "1000", {str(n) for n in range(1000, 1100, 10)}, "1001"),
        ("asset", "CASH", {"CASH", "CASH-01"}, "CASH-02"),
    ],
)
def test_next_account_code(account_type, parent, taken, expected):
    assert next_account_code(account_type=account_type, parent_code=parent, taken=taken) == expected
