"""Ledger account purposes, and a number sequence for manual journals.

``chart_of_accounts.purpose`` says what an account is for, so forms can offer
only the accounts that apply. Existing accounts are classified from how the
tenant already uses them (its products and fee types), then from the standard
chart's codes. Anything else stays NULL and is offered by account type alone.

Revision: 023
Depends on: 022
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None

_PURPOSES = (
    "cash", "loan_receivable", "interest_receivable", "fee_receivable",
    "payroll_clearing", "member_savings", "share_capital",
    "loan_interest_income", "fee_income", "loan_loss_expense", "general",
)

# (purpose, account type, accounts already used that way)
_IN_USE = (
    ("member_savings", "liability", "id IN (SELECT liability_account_id FROM savings_products)"),
    ("share_capital", "equity", "id IN (SELECT share_capital_account_id FROM share_products)"),
    ("loan_receivable", "asset", "code IN (SELECT gl_principal_receivable_code FROM loan_products)"),
    ("interest_receivable", "asset", "code IN (SELECT gl_interest_receivable_code FROM loan_products)"),
    ("loan_interest_income", "income", "code IN (SELECT gl_interest_income_code FROM loan_products)"),
    ("loan_loss_expense", "expense", "code IN (SELECT gl_loan_loss_expense_code FROM loan_products)"),
    ("fee_income", "income", "code IN (SELECT gl_income_account_code FROM fee_types)"),
    ("fee_receivable", "asset", "code IN (SELECT gl_receivable_account_code FROM fee_types)"),
)

# The standard chart (app/platform_/seeds/chart_of_accounts.py), frozen here.
# Matched on the name too: a tenant may have reused a code for something else.
_STANDARD = (
    ("1000", "Cash and Cash Equivalents", "cash"),
    ("1100", "Member Loans Receivable", "loan_receivable"),
    ("1200", "Share Capital Receivable", "fee_receivable"),
    ("1300", "Interest Receivable", "interest_receivable"),
    ("2000", "Member Savings", "member_savings"),
    ("2100", "Fixed Deposits", "member_savings"),
    ("2200", "External Borrowings", "general"),
    ("3000", "Share Capital", "share_capital"),
    ("3100", "Retained Surplus", "general"),
    ("3200", "Statutory Reserve", "general"),
    ("4000", "Interest on Loans", "loan_interest_income"),
    ("4100", "Membership Fees", "fee_income"),
    ("4200", "Annual Subscription Fees", "fee_income"),
    ("4300", "Penalties and Charges", "fee_income"),
    ("5000", "Operating Expenses", "general"),
    ("5100", "Interest on Savings", "general"),
    ("5200", "Loan Write-offs", "loan_loss_expense"),
)


def upgrade() -> None:
    op.add_column("chart_of_accounts", sa.Column("purpose", sa.Text(), nullable=True))
    allowed = ", ".join(f"'{p}'" for p in _PURPOSES)
    op.create_check_constraint(
        "ck_coa_purpose", "chart_of_accounts", f"purpose IN ({allowed})"
    )
    for purpose, account_type, condition in _IN_USE:
        op.execute(
            f"UPDATE chart_of_accounts SET purpose = '{purpose}' "
            f"WHERE purpose IS NULL AND account_type = '{account_type}' AND {condition}"
        )
    for code, name, purpose in _STANDARD:
        op.execute(
            f"UPDATE chart_of_accounts SET purpose = '{purpose}' "
            f"WHERE purpose IS NULL AND code = '{code}' AND name = '{name}'"
        )
    op.execute("CREATE SEQUENCE IF NOT EXISTS manual_journal_number_seq START 1")


def downgrade() -> None:
    op.execute("DROP SEQUENCE IF EXISTS manual_journal_number_seq")
    op.drop_constraint("ck_coa_purpose", "chart_of_accounts", type_="check")
    op.drop_column("chart_of_accounts", "purpose")
