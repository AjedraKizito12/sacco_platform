"""Invoice numbers through a SECURITY DEFINER function (no runtime DDL).

The app's DB role cannot create sequences, so the yearly
``platform.invoice_seq_YYYY`` is created on demand by
``platform.next_invoice_seq_value(year)``, which runs as its owner. Existing
yearly sequences are reused unchanged.

Revision: 017
Depends on: 016
"""
from __future__ import annotations

from alembic import op
from app.platform_.billing.invoice_sequence import DROP_FUNCTION_SQL, INSTALL_STATEMENTS

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in INSTALL_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute(DROP_FUNCTION_SQL)
