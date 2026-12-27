"""DB-level append-only enforcement on the tenant money tables (CLAUDE.md rule 4).

Each DB test builds its own throwaway schema with minimal stand-in tables, so
the trigger is exercised in isolation from the suite's tenant_test schema.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from alembic.config import Config
from app.modules.ledger.append_only import (
    APPEND_ONLY_TABLES,
    install_statements,
    uninstall_statements,
)
from app.platform_.provisioning.migrations import _INI_PATH, run_tenant_migrations

_REPO_ROOT = Path(__file__).resolve().parents[3]


async def _run(engine: AsyncEngine, schema: str, *statements: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        for statement in statements:
            await conn.execute(text(statement))


async def _lock_trigger_count(engine: AsyncEngine, schema: str) -> int:
    async with engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_trigger t "
                        "JOIN pg_class c ON c.oid = t.tgrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = :schema AND t.tgname LIKE '%\\_append\\_only\\_%'"
                    ),
                    {"schema": schema},
                )
            ).scalar_one()
        )


@pytest.fixture
async def locked_schema(test_engine: AsyncEngine) -> AsyncGenerator[str, None]:
    schema = f"tenant_ao_{uuid.uuid4().hex[:8]}"
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        await _run(
            test_engine,
            schema,
            *(f"CREATE TABLE {table} (id int)" for table in APPEND_ONLY_TABLES),
            *install_statements(),
        )
        yield schema
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))


def test_append_only_tables_are_the_five_money_tables() -> None:
    assert APPEND_ONLY_TABLES == (
        "journal_entries",
        "journal_lines",
        "savings_transactions",
        "share_transactions",
        "loan_repayments",
    )


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
async def test_insert_allowed_update_delete_truncate_rejected(
    test_engine: AsyncEngine, locked_schema: str, table: str
) -> None:
    await _run(test_engine, locked_schema, f"INSERT INTO {table} VALUES (1)")  # noqa: S608 — table from APPEND_ONLY_TABLES

    for operation, statement in (
        ("UPDATE", f"UPDATE {table} SET id = 2"),  # noqa: S608
        ("DELETE", f"DELETE FROM {table}"),  # noqa: S608
        ("TRUNCATE", f"TRUNCATE {table}"),
    ):
        with pytest.raises(DBAPIError) as excinfo:
            await _run(test_engine, locked_schema, statement)
        message = str(excinfo.value)
        assert table in message
        assert operation in message
        assert "is append-only" in message


async def test_install_is_idempotent(test_engine: AsyncEngine, locked_schema: str) -> None:
    await _run(test_engine, locked_schema, *install_statements())

    await _run(test_engine, locked_schema, "INSERT INTO journal_entries VALUES (1)")
    with pytest.raises(DBAPIError, match="is append-only"):
        await _run(test_engine, locked_schema, "DELETE FROM journal_entries")


async def test_function_lives_in_tenant_schema(
    test_engine: AsyncEngine, locked_schema: str
) -> None:
    async with test_engine.connect() as conn:
        schemas = (
            await conn.execute(
                text(
                    "SELECT n.nspname FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE p.proname = 'reject_append_only_mutation' AND n.nspname = ANY(:s)"
                ),
                {"s": [locked_schema, "public"]},
            )
        ).scalars().all()
    assert schemas == [locked_schema]


async def test_uninstall_removes_lock(test_engine: AsyncEngine, locked_schema: str) -> None:
    await _run(test_engine, locked_schema, "INSERT INTO journal_lines VALUES (1)")
    await _run(test_engine, locked_schema, *uninstall_statements())

    await _run(test_engine, locked_schema, "DELETE FROM journal_lines")
    assert await _lock_trigger_count(test_engine, locked_schema) == 0


def test_app_code_never_disables_triggers() -> None:
    offenders = [
        str(path.relative_to(_REPO_ROOT))
        for path in (_REPO_ROOT / "app").rglob("*.py")
        if "session_replication_role" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


async def test_migration_021_installs_and_removes_lock(test_engine: AsyncEngine) -> None:
    schema = f"tenant_ao_mig_{uuid.uuid4().hex[:8]}"
    # Provisioning creates the schema before migrating; mirror that.
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        assert await _lock_trigger_count(test_engine, schema) == 2 * len(APPEND_ONLY_TABLES)

        cfg = Config(str(_INI_PATH))
        cfg.attributes["tenant_schema"] = schema
        command.downgrade(cfg, "020")
        assert await _lock_trigger_count(test_engine, schema) == 0
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))


async def test_install_covers_only_the_tables_given(test_engine: AsyncEngine) -> None:
    schema = f"tenant_ao_sub_{uuid.uuid4().hex[:8]}"
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        await _run(
            test_engine,
            schema,
            "CREATE TABLE journal_entries (id int)",
            *install_statements(("journal_entries",)),
        )
        assert await _lock_trigger_count(test_engine, schema) == 2
        await _run(test_engine, schema, *uninstall_statements(("journal_entries",)))
        assert await _lock_trigger_count(test_engine, schema) == 0
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))


def test_migration_021_passes_its_own_frozen_table_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """021 must not follow later edits to APPEND_ONLY_TABLES; a new table needs a new migration."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "migration_021", _REPO_ROOT / "alembic/tenant/versions/021_ledger_append_only.py"
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    calls: list[tuple[str, tuple[object, ...]]] = []
    monkeypatch.setattr(migration, "install_statements", lambda *a: calls.append(("install", a)) or [])
    monkeypatch.setattr(migration, "uninstall_statements", lambda *a: calls.append(("uninstall", a)) or [])
    migration.upgrade()
    migration.downgrade()

    frozen = (
        "journal_entries",
        "journal_lines",
        "savings_transactions",
        "share_transactions",
        "loan_repayments",
    )
    assert calls == [("install", (frozen,)), ("uninstall", (frozen,))]
