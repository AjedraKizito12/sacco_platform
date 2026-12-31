"""Fee waivers: how much was forgiven, when, and the ledger entry that did it.

``fee_assessments`` already had ``waived_by`` and ``waiver_reason``, never used.
``waived_amount`` is what was still owed when the waiver was approved: less than the
fee when part of it had been paid. A fee is waived once, for good.

The starting roles get the new permissions, only where the SACCO still has a role of
that name that can see the pages involved: Cashier asks, Manager approves.

``_GRANTS`` is frozen here; app/modules/iam/permissions.py holds the living list.

Revision: 029
Depends on: 028
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "029"
down_revision = "028"
branch_labels = None
depends_on = None

_GRANTS = (("Manager", "fees.waive_approve"), ("Cashier", "fees.waive_request"))
_VIEWS = ("fees.view", "members.view")


def upgrade() -> None:
    op.add_column("fee_assessments", sa.Column("waived_amount", sa.Numeric(19, 4), nullable=True))
    op.add_column(
        "fee_assessments", sa.Column("waived_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column(
        "fee_assessments",
        sa.Column("waiver_journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_fa_waiver_journal", "fee_assessments", "journal_entries",
        ["waiver_journal_entry_id"], ["id"],
    )
    op.create_check_constraint(
        "ck_fa_waiver",
        "fee_assessments",
        "num_nonnulls(waived_amount, waived_at, waiver_journal_entry_id) IN (0, 3)"
        " AND (waived_amount IS NULL OR (status = 'waived' AND waived_amount > 0"
        " AND waived_amount <= amount AND waived_by IS NOT NULL AND waiver_reason IS NOT NULL))",
    )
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
    """Only while nothing has been waived: the ledger entries would lose their reason."""
    bind = op.get_bind()
    if bind.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM fee_assessments WHERE waived_amount IS NOT NULL)")
    ):
        raise RuntimeError(
            "Fees have been waived in this SACCO. Removing the amounts would leave ledger "
            "entries nobody can explain, so migration 029 can't be undone here."
        )
    bind.execute(sa.text("DELETE FROM staff_role_permissions WHERE permission LIKE 'fees.waive_%'"))
    op.drop_constraint("ck_fa_waiver", "fee_assessments")
    op.drop_constraint("fk_fa_waiver_journal", "fee_assessments")
    op.drop_column("fee_assessments", "waiver_journal_entry_id")
    op.drop_column("fee_assessments", "waived_at")
    op.drop_column("fee_assessments", "waived_amount")
