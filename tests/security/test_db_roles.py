"""The app's DB role can write rows but can never switch the ledger lock off.

Runs ``scripts.setup_db_roles`` against a scratch tenant schema with throwaway
roles, then connects as the app role and probes what it may and may not do.
"""
from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg2  # type: ignore[import-untyped]
import psycopg2.errors  # type: ignore[import-untyped]
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.ledger.append_only import install_statements
from scripts.setup_db_roles import setup_db_roles


def _url(user: str | None = None, password: str | None = None) -> str:
    url = make_url(re.sub(r"^postgresql\+asyncpg", "postgresql", os.environ["DATABASE_URL"]))
    if user is not None:
        url = url.set(username=user, password=password)
    return url.render_as_string(hide_password=False)


@dataclass
class Env:
    owner: str
    app: str
    schema: str
    extra_schema: str
    owner_password: str = "owner-pw-1"
    app_password: str = "app-pw-1"

    def setup(self, app_password: str | None = None) -> None:
        if app_password is not None:
            self.app_password = app_password
        conn = psycopg2.connect(_url())
        try:
            setup_db_roles(
                conn,
                owner_role=self.owner,
                app_role=self.app,
                owner_password=self.owner_password,
                app_password=self.app_password,
                schemas=[self.schema],
            )
        finally:
            conn.close()

    def connect(self, role: str, password: str) -> psycopg2.extensions.connection:
        conn = psycopg2.connect(_url(role, password))
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(f"SET search_path TO {self.schema}")
        return conn

    def as_app(self) -> psycopg2.extensions.connection:
        return self.connect(self.app, self.app_password)

    def as_owner(self) -> psycopg2.extensions.connection:
        return self.connect(self.owner, self.owner_password)


@pytest.fixture
def env() -> Iterator[Env]:
    tag = uuid.uuid4().hex[:6]
    e = Env(
        owner=f"t_owner_{tag}",
        app=f"t_app_{tag}",
        schema=f"tenant_roles_{tag}",
        extra_schema=f"tenant_later_{tag}",
    )
    conn = psycopg2.connect(_url())
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA {e.schema}")
        cur.execute(f"SET search_path TO {e.schema}")
        cur.execute("CREATE TABLE journal_entries (id serial PRIMARY KEY, memo text)")
        cur.execute("CREATE TABLE notes (id serial PRIMARY KEY, body text)")
        cur.execute("CREATE TYPE status_t AS ENUM ('a', 'b')")
        cur.execute("CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'")
        for statement in install_statements(("journal_entries",)):
            cur.execute(statement)
    try:
        yield e
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {e.schema} CASCADE")
            cur.execute(f"DROP SCHEMA IF EXISTS {e.extra_schema} CASCADE")
            for role in (e.app, e.owner):
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
                if cur.fetchone():
                    cur.execute(f"REASSIGN OWNED BY {role} TO CURRENT_USER")
                    cur.execute(f"DROP OWNED BY {role}")
                    cur.execute(f"DROP ROLE {role}")
        conn.close()


def _refused(conn: psycopg2.extensions.connection, statement: str) -> None:
    with conn.cursor() as cur, pytest.raises(psycopg2.errors.InsufficientPrivilege):
        cur.execute(statement)


def test_app_role_can_insert_but_not_rewrite_money_rows(env: Env) -> None:
    env.setup()
    conn = env.as_app()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO journal_entries (memo) VALUES ('x')")
        _refused(conn, "UPDATE journal_entries SET memo = 'y'")
        _refused(conn, "DELETE FROM journal_entries")
        _refused(conn, "TRUNCATE journal_entries")
    finally:
        conn.close()


def test_app_role_cannot_disable_the_lock(env: Env) -> None:
    env.setup()
    conn = env.as_app()
    try:
        _refused(conn, "ALTER TABLE journal_entries DISABLE TRIGGER ALL")
        _refused(conn, "SET session_replication_role = replica")
        _refused(conn, "CREATE TABLE x (i int)")
    finally:
        conn.close()


def test_app_role_has_dml_on_ordinary_tables(env: Env) -> None:
    env.setup()
    conn = env.as_app()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO notes (body) VALUES ('a') RETURNING id")
            (note_id,) = cur.fetchone()
            cur.execute("UPDATE notes SET body = 'b' WHERE id = %s", (note_id,))
            cur.execute("DELETE FROM notes WHERE id = %s", (note_id,))
            assert cur.rowcount == 1
    finally:
        conn.close()


def test_objects_are_owned_by_owner_role(env: Env) -> None:
    env.setup()
    conn = psycopg2.connect(_url())
    try:
        with conn.cursor() as cur:
            s = env.schema
            cur.execute(
                """
                SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %(s)s
                UNION ALL
                SELECT pg_get_userbyid(c.relowner) FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = %(s)s
                   AND c.relname IN ('journal_entries', 'notes', 'notes_id_seq')
                UNION ALL
                SELECT pg_get_userbyid(t.typowner) FROM pg_type t
                  JOIN pg_namespace n ON n.oid = t.typnamespace
                 WHERE n.nspname = %(s)s AND t.typname = 'status_t'
                UNION ALL
                SELECT pg_get_userbyid(p.proowner) FROM pg_proc p
                  JOIN pg_namespace n ON n.oid = p.pronamespace
                 WHERE n.nspname = %(s)s AND p.proname = 'f'
                """,
                {"s": s},
            )
            owners = [row[0] for row in cur.fetchall()]
            assert len(owners) == 6
            assert set(owners) == {env.owner}

            cur.execute(
                "SELECT rolsuper, pg_has_role(%s, %s, 'MEMBER') FROM pg_roles WHERE rolname = %s",
                (env.app, env.owner, env.app),
            )
            assert cur.fetchone() == (False, False)
    finally:
        conn.close()


def test_default_privileges_cover_objects_created_later(env: Env) -> None:
    env.setup()
    owner = env.as_owner()
    try:
        with owner.cursor() as cur:
            cur.execute("CREATE TABLE later (i int)")
            cur.execute(f"CREATE SCHEMA {env.extra_schema}")
            cur.execute(f"CREATE TABLE {env.extra_schema}.t (i int)")
    finally:
        owner.close()
    app = env.as_app()
    try:
        with app.cursor() as cur:
            cur.execute("INSERT INTO later VALUES (1)")
            cur.execute(f"INSERT INTO {env.extra_schema}.t VALUES (1)")  # noqa: S608 — test-generated schema name
    finally:
        app.close()


def test_setup_is_idempotent_and_rotates_password(env: Env) -> None:
    env.setup()
    env.setup(app_password="app-pw-2")
    env.as_app().close()
    with pytest.raises(psycopg2.OperationalError):
        env.connect(env.app, "app-pw-1")


def test_discovery_covers_platform_and_tenant_schemas_only(env: Env) -> None:
    from scripts.setup_db_roles import _discover_schemas

    conn = psycopg2.connect(_url())
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'platform'")
            made_platform = cur.fetchone() is None
            if made_platform:  # this file can run without the session schema setup
                cur.execute("CREATE SCHEMA platform")
            cur.execute("CREATE SCHEMA IF NOT EXISTS tenantx_lookalike")
            try:
                found = _discover_schemas(cur)
            finally:
                cur.execute("DROP SCHEMA tenantx_lookalike")
                if made_platform:
                    cur.execute("DROP SCHEMA platform")
    finally:
        conn.close()
    assert "platform" in found
    assert env.schema in found
    assert "tenantx_lookalike" not in found
    assert "public" not in found


def test_app_role_can_execute_functions_closed_to_public(env: Env) -> None:
    """platform.next_invoice_seq_value is REVOKEd from PUBLIC; if migration 017
    ran before the app role existed, setup must still grant it EXECUTE."""
    conn = psycopg2.connect(_url())
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE FUNCTION {env.schema}.g() RETURNS int LANGUAGE sql AS 'SELECT 2'")
            cur.execute(f"REVOKE ALL ON FUNCTION {env.schema}.g() FROM PUBLIC")
    finally:
        conn.close()
    env.setup()
    app = env.as_app()
    try:
        with app.cursor() as cur:
            cur.execute("SELECT g()")
            assert cur.fetchone() == (2,)
    finally:
        app.close()


def test_tenant_migration_022_is_noop_without_app_role() -> None:
    """A fresh tenant upgrades through 022 on a cluster with no sacco_app role
    (the test cluster), exactly the path provisioning takes."""
    from app.core.db_roles import APP_ROLE
    from app.platform_.provisioning.migrations import run_tenant_migrations

    schema = f"tenant_mig22_{uuid.uuid4().hex[:6]}"
    conn = psycopg2.connect(_url())
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
            assert cur.fetchone() is None
            cur.execute(f"CREATE SCHEMA {schema}")
        try:
            run_tenant_migrations(schema)
            with conn.cursor() as cur:
                cur.execute(f"SELECT version_num FROM {schema}.alembic_version")  # noqa: S608
                assert cur.fetchone() == ("022",)
        finally:
            with conn.cursor() as cur:
                cur.execute(f"DROP SCHEMA {schema} CASCADE")
    finally:
        conn.close()


async def test_invoice_function_ignores_app_role_temp_types(
    env: Env, test_engine: AsyncEngine
) -> None:
    """The SECURITY DEFINER invoice function must not resolve a type from the
    caller's pg_temp: a pg_temp.text domain with a hostile CHECK would run as
    the function's owner (the route from sacco_app to sacco_owner)."""
    env.setup()
    su = psycopg2.connect(_url())
    su.autocommit = True
    try:
        with su.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_proc WHERE proname = 'next_invoice_seq_value'")
            assert cur.fetchone(), "invoice function missing from the test DB"
            cur.execute(f"GRANT USAGE ON SCHEMA platform TO {env.app}")
            cur.execute(
                "GRANT EXECUTE ON FUNCTION platform.next_invoice_seq_value(integer)"
                f" TO {env.app}"
            )
        app = env.as_app()
        try:
            with app.cursor() as cur:
                cur.execute(
                    "CREATE DOMAIN pg_temp.text AS pg_catalog.text"
                    " CHECK (pg_catalog.length(VALUE) < 0)"
                )
                cur.execute("SELECT platform.next_invoice_seq_value(2097)")
                assert cur.fetchone()[0] >= 1
        finally:
            app.close()
    finally:
        with su.cursor() as cur:
            cur.execute("DROP SEQUENCE IF EXISTS platform.invoice_seq_2097")
            cur.execute(f"REVOKE ALL ON SCHEMA platform FROM {env.app}")
            cur.execute(
                "REVOKE ALL ON FUNCTION platform.next_invoice_seq_value(integer)"
                f" FROM {env.app}"
            )
        su.close()


def test_rerun_does_not_lock_tables_the_live_app_is_reading(env: Env) -> None:
    """Every deploy re-runs setup while the old app still serves traffic. Once
    ownership is right it must take no ACCESS EXCLUSIVE locks, so a reader
    holding a table open does not stall the deploy (or the reader)."""
    import threading

    env.setup()
    reader = psycopg2.connect(_url())
    try:
        with reader.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {env.schema}.notes")  # noqa: S608
            cur.fetchone()  # transaction stays open: ACCESS SHARE held
        done = threading.Event()
        errors: list[BaseException] = []

        def rerun() -> None:
            try:
                env.setup()
            except BaseException as exc:  # surfaced below
                errors.append(exc)
            finally:
                done.set()

        threading.Thread(target=rerun, daemon=True).start()
        finished = done.wait(timeout=10)
    finally:
        reader.rollback()
        reader.close()
    if not finished:
        done.wait(timeout=30)  # let the blocked run end before teardown
    assert finished, "setup re-run blocked behind a reader"
    assert errors == []
