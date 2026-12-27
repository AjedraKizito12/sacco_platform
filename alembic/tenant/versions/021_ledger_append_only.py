"""Tenant money tables become append-only at the database level (CLAUDE.md rule 4).

Installs ``reject_append_only_mutation()`` in the tenant schema plus a row
(UPDATE/DELETE) and a TRUNCATE trigger on each table in
``app.modules.ledger.append_only.APPEND_ONLY_TABLES``. INSERT is unaffected.

Revision: 021
Depends on: 020
"""
from __future__ import annotations

from alembic import op
from app.modules.ledger.append_only import install_statements, uninstall_statements

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in install_statements():
        op.execute(statement)


def downgrade() -> None:
    for statement in uninstall_statements():
        op.execute(statement)
