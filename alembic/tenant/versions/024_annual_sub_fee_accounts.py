"""Point the seeded Annual Subscription Fee at ledger accounts that exist.

ANNUAL_SUB was seeded with accounts 4101 and 1201, which the standard chart
never had, so every assessment failed. Use 4200 (Annual Subscription Fees) and
1200 (the receivable the membership fee uses). A SACCO that created 4101 or
1201 itself, or changed the fee's accounts, is left alone.

Revision: 024
Depends on: 023
"""
from __future__ import annotations

from alembic import op

revision = "024"
down_revision = "023"
branch_labels = None
depends_on = None

# (fee_types column, missing code, replacement code, replacement account type)
_REPOINT = (
    ("gl_income_account_code", "4101", "4200", "income"),
    ("gl_receivable_account_code", "1201", "1200", "asset"),
)


def upgrade() -> None:
    for column, old, new, account_type in _REPOINT:
        op.execute(
            f"UPDATE fee_types SET {column} = '{new}', updated_at = now() "
            f"WHERE code = 'ANNUAL_SUB' AND {column} = '{old}' "
            f"AND NOT EXISTS (SELECT 1 FROM chart_of_accounts WHERE code = '{old}') "
            f"AND EXISTS (SELECT 1 FROM chart_of_accounts "
            f"WHERE code = '{new}' AND account_type = '{account_type}')"
        )


def downgrade() -> None:
    """Nothing to undo: the old codes point at accounts that do not exist."""
