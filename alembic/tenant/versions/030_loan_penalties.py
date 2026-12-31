"""Loan penalties: paid by a loan repayment, and shown in the loan portfolio report.

``fee_collections.method`` gains ``loan_repayment``. Report rows written before this
show zero penalties, which is what every loan held until now.

Revision: 030
Depends on: 029
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "030"
down_revision = "029"
branch_labels = None
depends_on = None

_BEFORE = "method IN ('savings_deduction', 'cash', 'journal_voucher')"
_AFTER = "method IN ('savings_deduction', 'cash', 'journal_voucher', 'loan_repayment')"


def upgrade() -> None:
    op.drop_constraint("ck_fc_method", "fee_collections")
    op.create_check_constraint("ck_fc_method", "fee_collections", _AFTER)
    op.add_column(
        "report_loan_portfolio_rows",
        sa.Column("accrued_penalties", sa.Numeric(19, 4), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    """Only while no repayment has paid a penalty: the older code can't show or reverse one."""
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM fee_collections WHERE method = 'loan_repayment')")
    ):
        raise RuntimeError(
            "Loan repayments have paid penalties in this SACCO, so migration 030 can't be "
            "undone here."
        )
    op.drop_column("report_loan_portfolio_rows", "accrued_penalties")
    op.drop_constraint("ck_fc_method", "fee_collections")
    op.create_check_constraint("ck_fc_method", "fee_collections", _BEFORE)
