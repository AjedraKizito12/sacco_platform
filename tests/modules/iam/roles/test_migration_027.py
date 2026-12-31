"""Tenant migration 027: starting roles, and what existing staff are given."""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from app.modules.iam.permissions import ADMIN_PERMISSIONS, STARTING_ROLES
from app.platform_.provisioning.migrations import run_tenant_migrations
from tests.modules.fees.test_default_fee_accounts import _config, _rows, _run


@pytest.fixture
async def schema(test_engine: AsyncEngine) -> AsyncGenerator[str, None]:
    name = f"tenant_mig_{uuid.uuid4().hex[:8]}"
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {name}"))
    try:
        yield name
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {name} CASCADE"))


ROLES = (
    "SELECT r.name, r.description, p.permission FROM staff_roles r "
    "JOIN staff_role_permissions p ON p.role_id = r.id"
)
HOLDERS = (
    "SELECT u.email, r.name FROM staff_user_roles ur "
    "JOIN tenant_users u ON u.id = ur.user_id JOIN staff_roles r ON r.id = ur.role_id"
)
STARTING = {r.name for r in STARTING_ROLES}


def _person(email: str, *, admin: bool, active: bool = True, shadow: bool = False) -> str:
    return (
        "INSERT INTO tenant_users (id, email, full_name, is_active, is_admin, "  # noqa: S608
        "impersonation_id, created_at, updated_at) VALUES "
        f"(gen_random_uuid(), '{email}', 'P', {active}, {admin}, "
        f"{'gen_random_uuid()' if shadow else 'NULL'}, now(), now())"
    )


async def test_a_new_sacco_starts_with_the_three_roles_in_code(
    test_engine: AsyncEngine, schema: str
) -> None:
    run_tenant_migrations(schema)
    rows = await _rows(test_engine, schema, ROLES)
    assert {(name, about) for name, about, _ in rows} == {
        (r.name, r.description) for r in STARTING_ROLES
    }
    for role in STARTING_ROLES:
        assert {p for name, _, p in rows if name == role.name} == role.permissions
    assert await _rows(test_engine, schema, HOLDERS) == []


async def test_existing_staff_keep_what_they_could_do(
    test_engine: AsyncEngine, schema: str
) -> None:
    command.upgrade(_config(schema), "026")
    people = (
        _person("admin@x.example", admin=True),
        _person("am@x.example", admin=False),
        _person("off@x.example", admin=False, active=False),
        _person("shadow@x.example", admin=True, shadow=True),
    )
    await _run(test_engine, schema, *people)
    command.upgrade(_config(schema), "027")

    held: dict[object, set[object]] = {}
    for email, role in await _rows(test_engine, schema, HOLDERS):
        held.setdefault(email, set()).add(role)
    assert held == {
        "admin@x.example": STARTING,
        "am@x.example": {*STARTING, "Journal approver"},
        "off@x.example": {*STARTING, "Journal approver"},
    }
    extra = {p for name, _, p in await _rows(test_engine, schema, ROLES) if name == "Journal approver"}
    assert extra == {"ledger.journal_approve", "ledger.view"}
    # Between their three roles and what is_admin gives, the admin has it already.
    assert extra <= ADMIN_PERMISSIONS


async def test_downgrade_leaves_staff_as_they_were_and_can_be_repeated(
    test_engine: AsyncEngine, schema: str
) -> None:
    command.upgrade(_config(schema), "026")
    await _run(
        test_engine, schema,
        _person("admin@x.example", admin=True), _person("am@x.example", admin=False),
    )
    query = "SELECT id, email, is_admin, is_active FROM tenant_users ORDER BY email"
    before = await _rows(test_engine, schema, query)
    tables = f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{schema}'"  # noqa: S608
    tables_before = set(await _rows(test_engine, schema, tables))

    command.upgrade(_config(schema), "027")
    first = sorted(await _rows(test_engine, schema, HOLDERS))
    command.downgrade(_config(schema), "026")
    assert await _rows(test_engine, schema, query) == before
    assert set(await _rows(test_engine, schema, tables)) == tables_before
    command.upgrade(_config(schema), "027")
    assert sorted(await _rows(test_engine, schema, HOLDERS)) == first
