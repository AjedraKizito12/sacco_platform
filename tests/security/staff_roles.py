"""Seeding real roles and staff for tests that judge permissions for real."""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.iam.permissions import STARTING_ROLES
from app.modules.iam.roles.models import StaffRole, StaffRolePermission, StaffUserRole
from tests.ledger_lock import allow_ledger_cleanup
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _seed_tenant_user,
    _tenant_session,
    operator_headers,
    tenant_db_override,
)


@dataclass
class Sacco:
    """A SACCO with the three starting roles, and a client signed in as nobody."""

    c: AsyncClient
    engine: AsyncEngine
    seeded: Seeded
    roles: dict[str, uuid.UUID] = field(default_factory=dict)

    async def role(self, name: str, permissions: Iterable[str]) -> uuid.UUID:
        async with _tenant_session(self.engine, TEST_TENANT_SCHEMA) as s:
            role = StaffRole(name=name)
            s.add(role)
            await s.flush()
            s.add_all([StaffRolePermission(role_id=role.id, permission=p) for p in permissions])
        self.roles[name] = role.id
        return role.id

    async def staff(self, *roles: str, is_admin: bool = False) -> uuid.UUID:
        user_id = await _seed_tenant_user(
            self.engine, TEST_TENANT_SCHEMA, seeded=self.seeded, is_admin=is_admin
        )
        async with _tenant_session(self.engine, TEST_TENANT_SCHEMA) as s:
            s.add_all([StaffUserRole(user_id=user_id, role_id=self.roles[r]) for r in roles])
        return user_id

    async def permissions_in(self, role: str) -> set[str]:
        async with _tenant_session(self.engine, TEST_TENANT_SCHEMA) as s:
            return set(
                await s.scalars(
                    select(StaffRolePermission.permission).where(
                        StaffRolePermission.role_id == self.roles[role]
                    )
                )
            )

    async def call(
        self, who: uuid.UUID, method: str, path: str, body: object = None, **headers: str
    ) -> Response:
        return await self.c.request(
            method, path, json=body, headers={**operator_headers(who), **headers}
        )


@asynccontextmanager
async def sacco(engine: AsyncEngine) -> AsyncIterator[Sacco]:
    seeded = Seeded()
    async with tenant_db_override(engine, TEST_TENANT_SCHEMA), _client() as c:
        x = Sacco(c, engine, seeded)
        try:
            for role in STARTING_ROLES:
                await x.role(role.name, role.permissions)
            yield x
        finally:
            async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
                await s.execute(delete(StaffUserRole))
                await s.execute(delete(StaffRole))
                await s.execute(text("DELETE FROM approval_settings"))
                await s.execute(text("DELETE FROM approval_actions"))
                await s.execute(text("DELETE FROM approval_requests"))
                await s.execute(text("DELETE FROM notification_events"))
                await allow_ledger_cleanup(s)
                await s.execute(text("DELETE FROM journal_lines WHERE journal_entry_id IN "
                                     "(SELECT id FROM journal_entries WHERE description = 'roles test')"))
                await s.execute(text("DELETE FROM journal_entries WHERE description = 'roles test'"))
                assert await s.scalar(select(func.count()).select_from(StaffRole)) == 0
            await seeded.cleanup(engine)
