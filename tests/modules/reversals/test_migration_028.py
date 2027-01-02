"""Tenant migration 028: links between entries, looser checks, two new permissions."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from app.modules.iam.permissions import STARTING_ROLES
from tests.modules.fees.test_default_fee_accounts import _config, _rows, _run
from tests.modules.iam.roles.test_migration_027 import ROLES, schema  # noqa: F401

SHAPE = """
SELECT 'column', table_name, column_name, data_type || is_nullable
FROM information_schema.columns WHERE table_schema = '{0}'
UNION ALL
SELECT 'constraint', conrelid::regclass::text, conname, pg_get_constraintdef(oid)
FROM pg_constraint WHERE connamespace = '{0}'::regnamespace
UNION ALL SELECT 'index', tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = '{0}'
"""


def _entry(entry_id: uuid.UUID, reverses: uuid.UUID | None = None) -> str:
    link = f"'{reverses}', 'mistake'" if reverses else "NULL, NULL"
    return (
        "INSERT INTO journal_entries (id, reference, description, posted_by, idempotency_key, "  # noqa: S608
        f"reversal_of_id, reversal_reason) VALUES ('{entry_id}', 'R', 'D', gen_random_uuid(), "
        f"'{uuid.uuid4()}', {link})"
    )


async def _granted(engine: AsyncEngine, schema: str) -> set[tuple[object, object]]:  # noqa: F811
    return {
        (name, p) for name, _, p in await _rows(engine, schema, ROLES)
        if str(p).startswith("reversals.")
    }


async def test_up_down_up_changes_only_what_it_should(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "027")
    shape, roles = SHAPE.format(schema), set(await _rows(test_engine, schema, ROLES))
    before = set(await _rows(test_engine, schema, shape))

    command.upgrade(_config(schema), "028")
    after = set(await _rows(test_engine, schema, shape))
    assert {r[2] for r in after - before} == {
        "reversal_of_id", "reversal_reason", "fk_je_reversal_of", "uq_je_reversal_of",
        "ck_je_reversal", "ck_fc_amount", "ck_lr_amount", "ck_lr_principal_applied",
        "ck_lr_interest_applied", "ck_lr_penalties_applied", "ck_lr_overpayment",
    }
    assert await _granted(test_engine, schema) == {
        ("Manager", "reversals.approve"), ("Cashier", "reversals.request"),
    }

    command.downgrade(_config(schema), "027")
    assert set(await _rows(test_engine, schema, shape)) == before
    assert set(await _rows(test_engine, schema, ROLES)) == roles
    command.upgrade(_config(schema), "028")
    assert set(await _rows(test_engine, schema, shape)) == after


async def test_starting_roles_match_the_code(test_engine: AsyncEngine, schema: str) -> None:  # noqa: F811
    command.upgrade(_config(schema), "028")
    rows = await _rows(test_engine, schema, ROLES)
    for role in STARTING_ROLES:
        # Later migrations add their own; test_migration_029 compares the whole list.
        found = {p for name, _, p in rows if name == role.name}
        added_later = ("fees.waive_", "members.edit", "members.identity_")
        assert found == {p for p in role.permissions if not p.startswith(added_later)}


async def test_only_roles_that_can_see_the_pages_are_given_it(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "027")
    await _run(
        test_engine, schema,
        "DELETE FROM staff_role_permissions WHERE permission = 'shares.view' "
        "AND role_id = (SELECT id FROM staff_roles WHERE name = 'Cashier')",
        "UPDATE staff_roles SET name = 'Boss' WHERE name = 'Manager'",
    )
    command.upgrade(_config(schema), "028")
    assert await _granted(test_engine, schema) == set()


async def test_it_enforces_once_and_cannot_be_undone_after_a_reversal(
    test_engine: AsyncEngine, schema: str  # noqa: F811
) -> None:
    command.upgrade(_config(schema), "028")
    original, reversal = uuid.uuid4(), uuid.uuid4()
    await _run(test_engine, schema, _entry(original), _entry(reversal, original))
    with pytest.raises(IntegrityError, match="uq_je_reversal_of"):
        await _run(test_engine, schema, _entry(uuid.uuid4(), original))
    itself = uuid.uuid4()
    with pytest.raises(IntegrityError, match="ck_je_reversal"):
        await _run(test_engine, schema, _entry(itself, itself))
    with pytest.raises(RuntimeError, match="can't be undone"):
        command.downgrade(_config(schema), "027")
    assert await _rows(test_engine, schema, "SELECT version_num FROM alembic_version") == [("028",)]
    assert len(await _rows(test_engine, schema, "SELECT id FROM journal_entries")) == 2
