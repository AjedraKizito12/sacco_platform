"""Which ledger accounts each form may use. Pure: no DB, no I/O.

``ChartOfAccount.purpose`` says what an account is for. ``ACCOUNT_USES`` says
which purposes each place that asks for an account accepts. The API returns the
result as ``AccountOut.usable_for`` (the portal filters its pickers on it) and
``LedgerService.require_usable_account`` enforces the same rule on posting, so
the list an operator sees and what the API accepts can't drift apart.
"""
from __future__ import annotations

from typing import Literal, NamedTuple

AccountPurpose = Literal[
    "cash",
    "loan_receivable",
    "interest_receivable",
    "fee_receivable",
    "payroll_clearing",
    "member_savings",
    "share_capital",
    "loan_interest_income",
    "fee_income",
    "loan_loss_expense",
    "general",
]

AccountUse = Literal[
    "cash_payment",
    "payroll_clearing",
    "loan_payout_internal",
    "fee_journal_voucher",
    "savings_liability",
    "share_capital",
    "loan_principal_receivable",
    "loan_interest_receivable",
    "loan_interest_income",
    "loan_loss_expense",
    "fee_income",
    "fee_receivable",
]

# purpose -> the account types it can be given to.
PURPOSE_TYPES: dict[str, frozenset[str]] = {
    "cash": frozenset({"asset"}),
    "loan_receivable": frozenset({"asset"}),
    "interest_receivable": frozenset({"asset"}),
    "fee_receivable": frozenset({"asset"}),
    "payroll_clearing": frozenset({"asset", "liability"}),
    "member_savings": frozenset({"liability"}),
    "share_capital": frozenset({"equity"}),
    "loan_interest_income": frozenset({"income"}),
    "fee_income": frozenset({"income"}),
    "loan_loss_expense": frozenset({"expense"}),
    "general": frozenset({"asset", "liability", "equity", "income", "expense"}),
}


class UseRule(NamedTuple):
    label: str
    types: frozenset[str]
    purposes: frozenset[str]


def _rule(label: str, types: set[str], purposes: set[str]) -> UseRule:
    return UseRule(label, frozenset(types), frozenset(purposes))


ACCOUNT_USES: dict[AccountUse, UseRule] = {
    "cash_payment": _rule("a cash or bank payment", {"asset"}, {"cash"}),
    "payroll_clearing": _rule(
        "payroll deductions", {"asset", "liability"}, {"cash", "payroll_clearing"}
    ),
    "loan_payout_internal": _rule(
        "an internal loan payout",
        {"asset", "liability"},
        {"cash", "payroll_clearing", "general"},
    ),
    "fee_journal_voucher": _rule(
        "a journal voucher fee collection",
        {"asset", "liability", "expense"},
        {"payroll_clearing", "general"},
    ),
    "savings_liability": _rule("member savings", {"liability"}, {"member_savings"}),
    "share_capital": _rule("share capital", {"equity"}, {"share_capital"}),
    "loan_principal_receivable": _rule("loan principal", {"asset"}, {"loan_receivable"}),
    "loan_interest_receivable": _rule(
        "loan interest receivable", {"asset"}, {"interest_receivable"}
    ),
    "loan_interest_income": _rule(
        "loan interest income", {"income"}, {"loan_interest_income"}
    ),
    "loan_loss_expense": _rule("loan losses", {"expense"}, {"loan_loss_expense"}),
    "fee_income": _rule("fee income", {"income"}, {"fee_income"}),
    "fee_receivable": _rule("fees receivable", {"asset"}, {"fee_receivable"}),
}


def is_usable(use: AccountUse, *, account_type: str, purpose: str | None) -> bool:
    """An account with no purpose yet is judged on its type alone.

    That keeps accounts a SACCO added before purposes existed selectable.
    """
    rule = ACCOUNT_USES[use]
    return account_type in rule.types and (purpose is None or purpose in rule.purposes)


def usable_for(*, account_type: str, purpose: str | None) -> list[AccountUse]:
    return [
        use
        for use in ACCOUNT_USES
        if is_usable(use, account_type=account_type, purpose=purpose)
    ]
