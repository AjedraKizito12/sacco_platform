"""The seeded fees must point at ledger accounts the standard chart really has."""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from alembic.config import Config
from app.modules.fees import beat
from app.platform_.provisioning.migrations import _INI_PATH, run_tenant_migrations
from app.platform_.seeds.chart_of_accounts import CHART_OF_ACCOUNTS
from app.platform_.seeds.defaults import DEFAULT_FEE_TYPES
from app.platform_.seeds.runner import seed_defaults


def _config(schema: str) -> Config:
    cfg = Config(str(_INI_PATH))
    cfg.attributes["tenant_schema"] = schema
    return cfg


async def _run(engine: AsyncEngine, schema: str, *statements: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        for statement in statements:
            await conn.execute(text(statement))


async def _rows(engine: AsyncEngine, schema: str, query: str) -> list[tuple[object, ...]]:
    async with engine.begin() as conn:
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        return [tuple(row) for row in (await conn.execute(text(query))).all()]


async def _annual_sub_codes(engine: AsyncEngine, schema: str) -> tuple[object, ...]:
    rows = await _rows(
        engine,
        schema,
        "SELECT gl_income_account_code, gl_receivable_account_code "
        "FROM fee_types WHERE code = 'ANNUAL_SUB'",
    )
    return rows[0]


@pytest.fixture
async def seeded_schema(test_engine: AsyncEngine) -> AsyncGenerator[str, None]:
    """A tenant as provisioning leaves it: migrated, then seeded."""
    schema = f"tenant_fee_{uuid.uuid4().hex[:8]}"
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        await seed_defaults(test_engine, schema)
        yield schema
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))


def test_seeded_fees_use_accounts_in_the_standard_chart() -> None:
    purposes = {a["code"]: a["purpose"] for a in CHART_OF_ACCOUNTS}
    for fee in DEFAULT_FEE_TYPES:
        assert purposes.get(str(fee["gl_income_account_code"])) == "fee_income", fee["code"]
        assert purposes.get(str(fee["gl_receivable_account_code"])) == "fee_receivable", fee["code"]


async def test_scheduled_run_charges_the_annual_fee(
    test_engine: AsyncEngine, seeded_schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Today(date):
        @classmethod
        def today(cls) -> date:
            return date(2027, 1, 1)

    monkeypatch.setattr(beat, "date", _Today)
    await _run(
        test_engine,
        seeded_schema,
        "INSERT INTO members (id, member_number, full_name, date_of_birth, gender, status) "
        "VALUES (gen_random_uuid(), 'M-1', 'Test Member', '1990-01-01', 'female', 'active')",
    )

    assert await beat._assess_scheduled_for_tenant(seeded_schema, test_engine) == 1
    assert await beat._assess_scheduled_for_tenant(seeded_schema, test_engine) == 0

    lines = await _rows(
        test_engine,
        seeded_schema,
        "SELECT a.code, l.debit_amount::int, l.credit_amount::int FROM journal_lines l "
        "JOIN chart_of_accounts a ON a.id = l.account_id ORDER BY a.code",
    )
    assert lines == [("1200", 50000, 0), ("4200", 0, 50000)]


async def test_migration_024_repoints_the_broken_fee(
    test_engine: AsyncEngine, seeded_schema: str
) -> None:
    break_fee = (
        "UPDATE fee_types SET gl_income_account_code = '4101', "
        "gl_receivable_account_code = '1201' WHERE code = 'ANNUAL_SUB'"
    )
    command.downgrade(_config(seeded_schema), "023")
    await _run(test_engine, seeded_schema, break_fee)
    run_tenant_migrations(seeded_schema)
    assert await _annual_sub_codes(test_engine, seeded_schema) == ("4200", "1200")

    # A SACCO that opened 4101 itself keeps it.
    command.downgrade(_config(seeded_schema), "023")
    await _run(
        test_engine,
        seeded_schema,
        break_fee,
        "INSERT INTO chart_of_accounts (id, code, name, account_type, is_active) "
        "VALUES (gen_random_uuid(), '4101', 'Our own account', 'income', true)",
    )
    run_tenant_migrations(seeded_schema)
    assert await _annual_sub_codes(test_engine, seeded_schema) == ("4101", "1200")
