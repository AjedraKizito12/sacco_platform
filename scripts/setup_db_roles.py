#!/usr/bin/env python3
"""Create the owner and app DB roles and put every schema object in its place.

Run as the cluster superuser on every deploy, before migrations:
    DATABASE_URL=<superuser url> DB_OWNER_PASSWORD=... DB_APP_PASSWORD=... \\
        python -m scripts.setup_db_roles

Idempotent. Re-running re-sets both passwords to the env values (rotation),
re-asserts ownership (catching anything a superuser created since) and the
grants. See docs/superpowers/specs/2026-12-28-db-role-split-design.md.

- The owner role owns the ``platform`` schema and every ``tenant_*`` schema
  plus all their tables, views, sequences, types and functions.
- The app role gets USAGE + DML on all of it (and, through default
  privileges, on whatever the owner creates later), but loses
  UPDATE/DELETE/TRUNCATE on the append-only money tables. It is not a
  superuser, owns nothing and is not a member of the owner role, so it cannot
  disable the ledger triggers.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from typing import Any

import psycopg2  # type: ignore[import-untyped]
from psycopg2 import sql

from app.core.db_roles import APP_ROLE, OWNER_ROLE
from app.modules.ledger.append_only import APPEND_ONLY_TABLES, revoke_mutation_statements

LOCK_TIMEOUT = "5s"

_ROLE_ATTRS = {
    "owner": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE",
    "app": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT",
}

# relkind -> the ALTER command that changes its owner.
_RELATION_ALTER = {
    "r": "TABLE",
    "p": "TABLE",
    "f": "FOREIGN TABLE",
    "v": "VIEW",
    "m": "MATERIALIZED VIEW",
    "S": "SEQUENCE",
}


def _ensure_role(cur: Any, role: str, attrs: str, password: str) -> None:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
    verb = "ALTER" if cur.fetchone() else "CREATE"
    cur.execute(
        sql.SQL("{} ROLE {} " + attrs + " PASSWORD {}").format(
            sql.SQL(verb), sql.Identifier(role), sql.Literal(password)
        )
    )


def _discover_schemas(cur: Any) -> list[str]:
    cur.execute(
        "SELECT nspname FROM pg_namespace"
        " WHERE nspname = 'platform' OR nspname LIKE 'tenant\\_%'"
        " ORDER BY nspname"
    )
    return [row[0] for row in cur.fetchall()]


def _transfer_ownership(cur: Any, schema: str, owner: str) -> None:
    """ALTER … OWNER only what the owner does not already own.

    ``ALTER … OWNER`` takes ACCESS EXCLUSIVE even when nothing changes, and this
    runs on every deploy while the old app still serves traffic, so a steady-
    state run must not touch objects that are already right.
    """
    owner_id = sql.Identifier(owner)
    cur.execute(
        "SELECT 1 FROM pg_namespace WHERE nspname = %s AND nspowner <> %s::regrole",
        (schema, owner),
    )
    if cur.fetchone():
        cur.execute(
            sql.SQL("ALTER SCHEMA {} OWNER TO {}").format(sql.Identifier(schema), owner_id)
        )
    # Sequences owned by a table column (serial/identity) follow their table;
    # ALTER SEQUENCE on them is an error, so they are skipped here.
    cur.execute(
        """
        SELECT c.relname, c.relkind FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = %s
           AND c.relowner <> %s::regrole
           AND c.relkind IN ('r', 'p', 'f', 'v', 'm', 'S')
           AND NOT (c.relkind = 'S' AND EXISTS (
                 SELECT 1 FROM pg_depend d
                  WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                    AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')))
         ORDER BY c.relkind, c.relname
        """,
        (schema, owner),
    )
    for name, relkind in cur.fetchall():
        cur.execute(
            sql.SQL("ALTER {} {}.{} OWNER TO {}").format(
                sql.SQL(_RELATION_ALTER[relkind]),
                sql.Identifier(schema),
                sql.Identifier(name),
                owner_id,
            )
        )
    # Standalone types: enums, domains, ranges, and composite types made with
    # CREATE TYPE (relkind 'c'). A table's row type and array types follow
    # their base object.
    cur.execute(
        """
        SELECT t.typname FROM pg_type t
          JOIN pg_namespace n ON n.oid = t.typnamespace
          LEFT JOIN pg_class c ON c.oid = t.typrelid
         WHERE n.nspname = %s
           AND t.typowner <> %s::regrole
           AND (t.typtype IN ('e', 'd', 'r') OR (t.typtype = 'c' AND c.relkind = 'c'))
        """,
        (schema, owner),
    )
    for (name,) in cur.fetchall():
        cur.execute(
            sql.SQL("ALTER TYPE {}.{} OWNER TO {}").format(
                sql.Identifier(schema), sql.Identifier(name), owner_id
            )
        )
    cur.execute(
        """
        SELECT p.oid::regprocedure::text FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = %s AND p.prokind IN ('f', 'p')
           AND p.proowner <> %s::regrole
        """,
        (schema, owner),
    )
    for (signature,) in cur.fetchall():
        # regprocedure text is already a quoted, schema-qualified signature.
        cur.execute(sql.SQL("ALTER ROUTINE " + signature + " OWNER TO {}").format(owner_id))


def _grant_app(cur: Any, schema: str, app: str) -> None:
    s, a = sql.Identifier(schema), sql.Identifier(app)
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, a))
    cur.execute(
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}"
        ).format(s, a)
    )
    cur.execute(
        sql.SQL("GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {} TO {}").format(s, a)
    )
    # Functions are executable by PUBLIC by default; this covers the ones
    # deliberately closed to PUBLIC (platform.next_invoice_seq_value) when
    # their migration ran before the app role existed.
    cur.execute(sql.SQL("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA {} TO {}").format(s, a))


def _revoke_money_rewrites(cur: Any, schema: str, app: str) -> None:
    cur.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = %s AND c.relkind IN ('r', 'p') AND c.relname = ANY(%s)",
        (schema, list(APPEND_ONLY_TABLES)),
    )
    present = tuple(sorted(row[0] for row in cur.fetchall()))
    if not present:
        return
    cur.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
    for statement in revoke_mutation_statements(app, present):
        cur.execute(statement)
    cur.execute("RESET search_path")


def setup_db_roles(
    conn: Any,
    *,
    owner_role: str,
    app_role: str,
    owner_password: str,
    app_password: str,
    schemas: Sequence[str] | None = None,
) -> None:
    """Create/alter both roles and apply ownership, grants and revokes.

    Roles, database grants and default privileges commit first; then each
    schema commits on its own, so locks are held one schema at a time and a
    failure leaves earlier schemas done (re-running is safe). ``lock_timeout``
    makes a table the live app is holding fail fast instead of queueing every
    reader behind the deploy.
    """
    owner, app = sql.Identifier(owner_role), sql.Identifier(app_role)
    with conn.cursor() as cur:
        cur.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        _ensure_role(cur, owner_role, _ROLE_ATTRS["owner"], owner_password)
        _ensure_role(cur, app_role, _ROLE_ATTRS["app"], app_password)
        cur.execute("SELECT current_database()")
        database = sql.Identifier(cur.fetchone()[0])
        cur.execute(sql.SQL("GRANT CONNECT, CREATE ON DATABASE {} TO {}").format(database, owner))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, app))
        for privileges, kind in (
            ("USAGE", "SCHEMAS"),
            ("SELECT, INSERT, UPDATE, DELETE", "TABLES"),
            ("USAGE, SELECT, UPDATE", "SEQUENCES"),
        ):
            cur.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE {} GRANT " + privileges + " ON " + kind
                    + " TO {}"
                ).format(owner, app)
            )
        conn.commit()

        for schema in schemas if schemas is not None else _discover_schemas(cur):
            _transfer_ownership(cur, schema, owner_role)
            _grant_app(cur, schema, app_role)
            _revoke_money_rewrites(cur, schema, app_role)
            conn.commit()
            print(f"[OK]   {schema}")


def main() -> None:
    missing = [k for k in ("DB_OWNER_PASSWORD", "DB_APP_PASSWORD") if not os.environ.get(k)]
    if missing:
        print(f"ERROR: {', '.join(missing)} not set", file=sys.stderr)
        sys.exit(1)
    url = re.sub(r"^postgresql\+asyncpg", "postgresql", os.environ["DATABASE_URL"])
    conn = psycopg2.connect(url)
    try:
        setup_db_roles(
            conn,
            owner_role=OWNER_ROLE,
            app_role=APP_ROLE,
            owner_password=os.environ["DB_OWNER_PASSWORD"],
            app_password=os.environ["DB_APP_PASSWORD"],
        )
    finally:
        conn.close()
    print(f"Roles {OWNER_ROLE} / {APP_ROLE} set up.")


if __name__ == "__main__":
    main()
