"""Reversals: a journal entry can point at the entry it takes back.

Every savings, share, fee and loan payment row has its own journal entry, so one
link covers them all, and its unique constraint is what makes "once only" hold
whatever the app does. Nothing already recorded changes.

A fee collection or loan repayment is taken back by a row with negative amounts, so
that every existing SUM stays right. Their checks now allow that: all amounts of a
row must share one sign.

The starting roles get the new permissions, only where the SACCO still has a role of
that name that can see all the pages involved: Cashier asks, Manager approves.

``_GRANTS`` is frozen here; app/modules/iam/permissions.py holds the living list.

Revision: 028
Depends on: 027
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "028"
down_revision = "027"
branch_labels = None
depends_on = None

_GRANTS = (("Manager", "reversals.approve"), ("Cashier", "reversals.request"))
_VIEWS = ("fees.view", "loans.view", "members.view", "savings.view", "shares.view")

# table, constraint, before, after
_CHECKS = (
    ("fee_collections", "ck_fc_amount", "amount > 0", "amount <> 0"),
    ("loan_repayments", "ck_lr_amount", "amount > 0", "amount <> 0"),
    *(
        (
            "loan_repayments",
            f"ck_lr_{column}",
            f"{column} >= 0",
            f"{column} * sign(amount) >= 0",
        )
        for column in ("principal_applied", "interest_applied", "penalties_applied", "overpayment")
    ),
)


def upgrade() -> None:
    op.add_column(
        "journal_entries",
        sa.Column("reversal_of_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("journal_entries", sa.Column("reversal_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_je_reversal_of", "journal_entries", "journal_entries", ["reversal_of_id"], ["id"]
    )
    op.create_unique_constraint("uq_je_reversal_of", "journal_entries", ["reversal_of_id"])
    op.create_check_constraint(
        "ck_je_reversal",
        "journal_entries",
        "(reversal_of_id IS NULL) = (reversal_reason IS NULL)"
        " AND reversal_of_id IS DISTINCT FROM id AND btrim(reversal_reason) <> ''",
    )
    for table, name, _, after in _CHECKS:
        op.drop_constraint(name, table)
        op.create_check_constraint(name, table, after)
    for role, permission in _GRANTS:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO staff_role_permissions (role_id, permission) "
                "SELECT r.id, :permission FROM staff_roles r WHERE r.name = :role AND "
                "(SELECT count(*) FROM staff_role_permissions p "
                " WHERE p.role_id = r.id AND p.permission = ANY(:views)) = :needed "
                "ON CONFLICT (role_id, permission) DO NOTHING"
            ),
            {"permission": permission, "role": role, "views": list(_VIEWS), "needed": len(_VIEWS)},
        )


def downgrade() -> None:
    """Only while nothing has been reversed: a reversal can't be un-recorded."""
    bind = op.get_bind()
    if bind.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM journal_entries WHERE reversal_of_id IS NOT NULL)")
    ):
        raise RuntimeError(
            "Transactions have been reversed in this SACCO. Removing the link between the "
            "entries would make its books unreadable, so migration 028 can't be undone here."
        )
    bind.execute(
        sa.text("DELETE FROM staff_role_permissions WHERE permission LIKE 'reversals.%'")
    )
    for table, name, before, _ in _CHECKS:
        op.drop_constraint(name, table)
        op.create_check_constraint(name, table, before)
    op.drop_constraint("ck_je_reversal", "journal_entries")
    op.drop_constraint("uq_je_reversal_of", "journal_entries")
    op.drop_constraint("fk_je_reversal_of", "journal_entries")
    op.drop_column("journal_entries", "reversal_reason")
    op.drop_column("journal_entries", "reversal_of_id")
