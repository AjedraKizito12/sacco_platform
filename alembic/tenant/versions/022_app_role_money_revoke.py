"""The app DB role loses UPDATE/DELETE/TRUNCATE on the money tables.

A second lock beside 021's triggers: the runtime role cannot even attempt a
rewrite. Skipped when the app role does not exist (test and fresh clusters);
``scripts/setup_db_roles.py`` applies the same revoke to every existing tenant.
``_TABLES`` is frozen here, like 021's.

Revision: 022
Depends on: 021
"""
from __future__ import annotations

from alembic import op
from app.core.db_roles import APP_ROLE
from app.modules.ledger.append_only import revoke_mutation_statements

revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None

_TABLES = (
    "journal_entries",
    "journal_lines",
    "savings_transactions",
    "share_transactions",
    "loan_repayments",
)


def _if_app_role_exists(statement: str) -> str:
    return (
        "DO $$ BEGIN "
        f"IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN "
        f"EXECUTE '{statement}'; "
        "END IF; END $$"
    )


def upgrade() -> None:
    for statement in revoke_mutation_statements(APP_ROLE, _TABLES):
        op.execute(_if_app_role_exists(statement))


def downgrade() -> None:
    # TRUNCATE was never granted to the app role, so only UPDATE/DELETE return.
    for table in _TABLES:
        op.execute(_if_app_role_exists(f"GRANT UPDATE, DELETE ON {table} TO {APP_ROLE}"))
