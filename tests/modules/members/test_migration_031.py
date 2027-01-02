"""Tenant migration 031: who may correct member details."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from tests.modules.fees.test_default_fee_accounts import _config, _rows, _run
from tests.modules.iam.roles.test_migration_027 import ROLES, schema  # noqa: F401

NEW = {
    ("Manager", "members.edit"), ("Manager", "members.identity_approve"),
    ("Loan officer", "members.edit"), ("Loan officer", "members.identity_request"),
}


async def test_up_down_up_only_grants(test_engine: AsyncEngine, schema: str) -> None:  # noqa: F811
    command.upgrade(_config(schema), "030")
    before = set(await _rows(test_engine, schema, ROLES))
    command.upgrade(_config(schema), "031")
    after = set(await _rows(test_engine, schema, ROLES))
    assert {(name, p) for name, _, p in after - before} == NEW and before < after
    command.downgrade(_config(schema), "030")
    assert set(await _rows(test_engine, schema, ROLES)) == before
    command.upgrade(_config(schema), "031")
    assert set(await _rows(test_engine, schema, ROLES)) == after


async def test_changed_roles_are_left_alone(test_engine: AsyncEngine, schema: str) -> None:  # noqa: F811
    command.upgrade(_config(schema), "030")
    await _run(
        test_engine, schema,
        "DELETE FROM staff_role_permissions WHERE permission = 'members.view' "
        "AND role_id = (SELECT id FROM staff_roles WHERE name = 'Manager')",
        "UPDATE staff_roles SET name = 'Credit team' WHERE name = 'Loan officer'",
    )
    before = set(await _rows(test_engine, schema, ROLES))
    command.upgrade(_config(schema), "031")
    assert set(await _rows(test_engine, schema, ROLES)) == before
