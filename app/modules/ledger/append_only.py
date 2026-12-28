"""Database-level append-only enforcement for the tenant money tables.

CLAUDE.md rule 4: financial rows are never updated or deleted; a reversal is a
new entry. Application code already behaves that way; these triggers make
Postgres refuse anything else, so a bug or a hand-run statement cannot rewrite
financial history. A role that is a superuser or owns the tables can still
disable triggers; the app's runtime role (``sacco_app``, ``app/core/db_roles.py``)
is neither, so SQL on the app's connection cannot (see
docs/security/threat-model.md).

For each table in ``APPEND_ONLY_TABLES`` a row-level ``BEFORE UPDATE OR
DELETE`` trigger and a statement-level ``BEFORE TRUNCATE`` trigger call one
shared function that always raises. ``INSERT`` is untouched. There is no
bypass in the trigger itself: the only way past it is Postgres's own
superuser-only replication-role switch, which only test cleanup uses
(``tests/ledger_lock.py``). Application code must never use it — a guard
test fails if the setting's name appears anywhere under ``app/``.

The SQL is unqualified, so every object is created in the tenant schema that
``search_path`` resolves to (tenant migration 021, and the test schema in
``tests/conftest.py``), never in ``public``.
"""
from __future__ import annotations

import re

# The tables locked today. Migration 021 keeps its own frozen copy of this
# list: adding a table here means writing a new tenant migration that installs
# the lock on it, never editing 021.
APPEND_ONLY_TABLES: tuple[str, ...] = (
    "journal_entries",
    "journal_lines",
    "savings_transactions",
    "share_transactions",
    "loan_repayments",
)

_FUNCTION = "reject_append_only_mutation"

_CREATE_FUNCTION = f"""
CREATE OR REPLACE FUNCTION {_FUNCTION}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP
        USING ERRCODE = '42501',
              HINT = 'Financial rows are never changed; post a reversing entry instead.';
END;
$$
"""


def _row_trigger(table: str) -> str:
    return f"{table}_append_only_row"


def _truncate_trigger(table: str) -> str:
    return f"{table}_append_only_truncate"


def install_statements(tables: tuple[str, ...] = APPEND_ONLY_TABLES) -> list[str]:
    """SQL that installs the lock on ``tables``. Idempotent; one statement per item."""
    statements = [_CREATE_FUNCTION]
    for table in tables:
        statements += [
            f"DROP TRIGGER IF EXISTS {_row_trigger(table)} ON {table}",
            f"CREATE TRIGGER {_row_trigger(table)} BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {_FUNCTION}()",
            f"DROP TRIGGER IF EXISTS {_truncate_trigger(table)} ON {table}",
            f"CREATE TRIGGER {_truncate_trigger(table)} BEFORE TRUNCATE ON {table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION {_FUNCTION}()",
        ]
    return statements


def uninstall_statements(tables: tuple[str, ...] = APPEND_ONLY_TABLES) -> list[str]:
    """SQL that removes the lock from ``tables`` and drops the function.

    Idempotent; one statement per item. Drop the function only once no table
    still uses it — a later migration that unlocks a subset must not call this.
    """
    statements: list[str] = []
    for table in tables:
        statements += [
            f"DROP TRIGGER IF EXISTS {_row_trigger(table)} ON {table}",
            f"DROP TRIGGER IF EXISTS {_truncate_trigger(table)} ON {table}",
        ]
    statements.append(f"DROP FUNCTION IF EXISTS {_FUNCTION}()")
    return statements


_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def revoke_mutation_statements(
    role: str, tables: tuple[str, ...] = APPEND_ONLY_TABLES
) -> list[str]:
    """SQL that takes UPDATE/DELETE/TRUNCATE on ``tables`` away from ``role``.

    A second lock beside the triggers: the app role cannot even attempt a
    rewrite. Unqualified, like ``install_statements``: resolved via search_path.
    """
    if not _ROLE_RE.match(role):
        raise ValueError(f"Invalid role name: {role!r}")
    return [f"REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM {role}" for table in tables]
