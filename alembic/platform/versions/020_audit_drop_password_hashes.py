"""Remove password hashes from old audit rows (platform log).

The app no longer writes them (app/core/audit/mixin.py). Only the
hashed_password key goes; the rows and everything else in them stay.

Revision: 020
Depends on: 019
"""
from __future__ import annotations

from alembic import op

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A state can also be JSON null, which the "-" operator refuses.
    for column in ("before_state", "after_state"):
        op.execute(
            f"UPDATE platform.audit_log SET {column} = {column} - 'hashed_password' "  # noqa: S608
            f"WHERE jsonb_typeof({column}) = 'object' "
            f"AND jsonb_exists({column}, 'hashed_password')"
        )


def downgrade() -> None:
    """Nothing to undo: the hashes are gone for good, on purpose."""
