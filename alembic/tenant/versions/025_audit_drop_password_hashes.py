"""Remove password hashes from old audit rows (one SACCO's log).

The app no longer writes them (app/core/audit/mixin.py). Only the
hashed_password key goes; the rows and everything else in them stay.

Revision: 025
Depends on: 024
"""
from __future__ import annotations

from alembic import op

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE audit_log SET before_state = before_state - 'hashed_password', "
        "after_state = after_state - 'hashed_password' "
        "WHERE jsonb_exists(before_state, 'hashed_password') "
        "OR jsonb_exists(after_state, 'hashed_password')"
    )


def downgrade() -> None:
    """Nothing to undo: the hashes are gone for good, on purpose."""
