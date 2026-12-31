"""Tenant migration 029: what a waiver records, and two new permissions."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from app.modules.iam.permissions import STARTING_ROLES
from tests.modules.fees.test_default_fee_accounts import _config, _rows, _run
from tests.modules.iam.roles.test_migration_027 import ROLES, schema  # noqa: F401
from tests.modules.reversals.test_migration_028 import SHAPE, _entry


async def _granted(engine: AsyncEngine, schema: str) -> set[tuple[object, object]]:  # noqa: F811
    return {
        (name, p) for name, _, p in await _rows(engine, schema, ROLES)
        if str(p).startswith("fees.waive_")
    }


async def test_up_down_up_changes_only_what_it_should(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "028")
    shape, roles = SHAPE.format(schema), set(await _rows(test_engine, schema, ROLES))
    before = set(await _rows(test_engine, schema, shape))

    command.upgrade(_config(schema), "029")
    after = set(await _rows(test_engine, schema, shape))
    assert {r[2] for r in after - before} == {
        "waived_amount", "waived_at", "waiver_journal_entry_id", "fk_fa_waiver_journal",
        "ck_fa_waiver",
    }
    assert await _granted(test_engine, schema) == {
        ("Manager", "fees.waive_approve"), ("Cashier", "fees.waive_request"),
    }

    command.downgrade(_config(schema), "028")
    assert set(await _rows(test_engine, schema, shape)) == before
    assert set(await _rows(test_engine, schema, ROLES)) == roles
    command.upgrade(_config(schema), "029")
    assert set(await _rows(test_engine, schema, shape)) == after


async def test_starting_roles_match_the_code(test_engine: AsyncEngine, schema: str) -> None:  # noqa: F811
    command.upgrade(_config(schema), "head")
    rows = await _rows(test_engine, schema, ROLES)
    for role in STARTING_ROLES:
        assert {p for name, _, p in rows if name == role.name} == role.permissions


async def test_only_roles_that_can_see_the_pages_are_given_it(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "028")
    await _run(
        test_engine, schema,
        "DELETE FROM staff_role_permissions WHERE permission = 'fees.view' "
        "AND role_id = (SELECT id FROM staff_roles WHERE name = 'Cashier')",
        "UPDATE staff_roles SET name = 'Boss' WHERE name = 'Manager'",
    )
    command.upgrade(_config(schema), "029")
    assert await _granted(test_engine, schema) == set()


async def test_it_keeps_waivers_whole_and_cannot_be_undone_after_one(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "029")
    charge, waiver, fee = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await _run(
        test_engine, schema, _entry(charge), _entry(waiver),
        "INSERT INTO fee_types (id, code, name, applicable_to, amount_kind, amount, currency, "  # noqa: S608
        "trigger_kind, gl_income_account_code, gl_receivable_account_code, is_active, "
        f"requires_collection) VALUES ('{fee}', 'X', 'X', 'member', 'fixed', 100, 'UGX', "
        "'manual', '1', '2', true, false)",
        "INSERT INTO fee_assessments (id, fee_type_id, target_type, target_id, period_start, "  # noqa: S608
        f"amount, currency, status, journal_entry_id) VALUES ('{fee}', '{fee}', 'member', "
        f"'{fee}', '2026-01-01', 100, 'UGX', 'assessed', '{charge}')",
    )

    def waive(amount: str, status: str = "waived", reason: str = "'kind'") -> str:
        return (
            f"UPDATE fee_assessments SET status = '{status}', waived_amount = {amount}, "  # noqa: S608
            f"waived_at = now(), waived_by = '{fee}', waiver_reason = {reason}, "
            f"waiver_journal_entry_id = '{waiver}'"
        )

    for bad in (waive("0"), waive("101"), waive("NULL"), waive("50", "paid"),
                waive("50", reason="NULL")):
        with pytest.raises(IntegrityError, match="ck_fa_waiver"):
            await _run(test_engine, schema, bad)
    await _run(test_engine, schema, waive("60"))
    with pytest.raises(RuntimeError, match="can't be undone"):
        command.downgrade(_config(schema), "028")
    assert await _rows(test_engine, schema, "SELECT version_num FROM alembic_version") == [("029",)]
