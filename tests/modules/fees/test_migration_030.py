"""Tenant migration 030: penalties paid by a loan repayment."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from tests.modules.fees.test_default_fee_accounts import _config, _rows, _run
from tests.modules.iam.roles.test_migration_027 import schema  # noqa: F401
from tests.modules.reversals.test_migration_028 import SHAPE, _entry


async def test_up_down_up_changes_only_what_it_should(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "029")
    shape = SHAPE.format(schema)
    before = set(await _rows(test_engine, schema, shape))
    command.upgrade(_config(schema), "030")
    after = set(await _rows(test_engine, schema, shape))
    assert {r[2] for r in after ^ before} == {"accrued_penalties", "ck_fc_method"}
    command.downgrade(_config(schema), "029")
    assert set(await _rows(test_engine, schema, shape)) == before
    command.upgrade(_config(schema), "030")
    assert set(await _rows(test_engine, schema, shape)) == after


async def test_it_cannot_be_undone_once_a_repayment_paid_a_penalty(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "029")
    entry, fee = uuid.uuid4(), uuid.uuid4()
    await _run(
        test_engine, schema, _entry(entry),
        "INSERT INTO fee_types (id, code, name, applicable_to, amount_kind, amount, currency, "  # noqa: S608
        "trigger_kind, gl_income_account_code, gl_receivable_account_code, is_active, "
        f"requires_collection) VALUES ('{fee}', 'X', 'X', 'loan', 'fixed', 100, 'UGX', "
        "'manual', '1', '2', true, false)",
        "INSERT INTO fee_assessments (id, fee_type_id, target_type, target_id, period_start, "  # noqa: S608
        f"amount, currency, status, journal_entry_id) VALUES ('{fee}', '{fee}', 'loan', "
        f"'{fee}', '2026-01-01', 100, 'UGX', 'paid', '{entry}')",
    )
    pay = (
        "INSERT INTO fee_collections (id, fee_assessment_id, amount, method, collected_by, "  # noqa: S608
        "journal_entry_id, idempotency_key, source_id) VALUES "
        f"('{fee}', '{fee}', 100, 'loan_repayment', '{fee}', '{entry}', 'k', '{fee}')"
    )
    with pytest.raises(IntegrityError, match="ck_fc_method"):
        await _run(test_engine, schema, pay)
    command.upgrade(_config(schema), "030")
    await _run(test_engine, schema, pay)
    with pytest.raises(RuntimeError, match="can't be undone"):
        command.downgrade(_config(schema), "029")
    assert await _rows(test_engine, schema, "SELECT version_num FROM alembic_version") == [("030",)]
