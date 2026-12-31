"""Requests against the running app with its REAL session dependencies.

``world`` seeds one SACCO in the test schema and starts the app on the test's own
event loop; ``call`` sends one request and can look at the database at the moment
the reply starts, which an ordinary test client can't do.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.core.db as core_db
from app.main import app, lifespan
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.ledger.models import ChartOfAccount
from app.modules.members.models import Member
from app.modules.savings.models import SavingsAccount, SavingsProduct
from app.platform_.models import PlatformUser, Tenant
from tests.ledger_lock import allow_ledger_cleanup

SCHEMA = "tenant_test"
SECRET = "db-internal-host-10-0-0-5"



@dataclass
class Reply:
    status: int = 0
    body: bytes = b""
    seen: Any = None  # what the database held when the reply started


Probe = Callable[[], Awaitable[Any]]


async def call(
    method: str,
    path: str,
    headers: dict[str, str],
    payload: Any = None,
    probe: Probe | None = None,
) -> Reply:
    """One request. ``probe`` runs as the reply starts, before the client has it."""
    reply = Reply()
    body = json.dumps(payload).encode()
    raw = {"host": "test", "content-type": "application/json", **headers}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in raw.items()],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            reply.status = message["status"]
            if probe is not None:
                reply.seen = await probe()
        elif message["type"] == "http.response.body":
            reply.body += message.get("body", b"")

    try:
        await app(scope, receive, send)
    except Exception:
        # Raised again after the reply went out: the client only saw the reply.
        if not reply.status:
            raise
    return reply


class BrokenSave(AsyncSession):
    """Fails while saving. ``saved_first``: the save worked but the answer was lost."""

    saved_first = False

    async def commit(self) -> None:
        if self.saved_first:
            await super().commit()
        else:
            await self.flush()
            await self.rollback()
        raise OperationalError(f"COMMIT {SECRET}", {}, Exception(SECRET))


class SavedButLost(BrokenSave):
    saved_first = True


@dataclass
class World:
    engine: AsyncEngine
    tenant_id: uuid.UUID
    staff: dict[str, str]
    platform: dict[str, str]
    member: dict[str, str]
    approver_id: uuid.UUID
    member_id: uuid.UUID
    cash_id: uuid.UUID
    savings_id: uuid.UUID

    async def count(self, table: str, column: str, value: object) -> int:
        async with self.engine.connect() as conn:
            return int(
                await conn.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE {column} = :v"), {"v": value}  # noqa: S608
                )
                or 0
            )


@asynccontextmanager
async def world(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[World]:
    """One SACCO with staff, a member and a savings account. Built inside the test
    so every connection belongs to the test's own event loop."""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core_db, "engine", engine)
    monkeypatch.setattr(core_db, "AsyncSessionFactory", factory)
    tag = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    slug = f"save-{tag}"
    async with factory() as s, s.begin():
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        await s.execute(
            text("DELETE FROM platform.tenants WHERE schema_name = :s"), {"s": SCHEMA}
        )
        tenant = Tenant(
            slug=slug, schema_name=SCHEMA, name="Save SACCO", status="active", is_active=True,
            subscription_status="active", created_at=now, updated_at=now,
        )
        admin = PlatformUser(
            email=f"save-{tag}@test.example", full_name="Admin", is_active=True,
            is_superuser=True, role="superuser", created_at=now, updated_at=now,
        )
        staff = TenantUser(
            email=f"staff-{tag}@test.example", full_name="Staff", is_active=True,
            is_admin=True, created_at=now, updated_at=now,
        )
        approver = TenantUser(
            email=f"approver-{tag}@test.example", full_name="Approver", is_active=True,
            is_admin=True, created_at=now, updated_at=now,
        )
        member = Member(
            member_number=f"SAVE-{tag}", full_name="Save Member",
            date_of_birth=date(1990, 1, 1), gender="other", email=f"m-{tag}@test.example",
            status="active", portal_enabled=True,
        )
        cash = ChartOfAccount(
            code=f"SC-{tag}", name="Cash", account_type="asset", purpose="cash"
        )
        owed = ChartOfAccount(
            code=f"SL-{tag}", name="Savings", account_type="liability", purpose="member_savings"
        )
        s.add_all([tenant, admin, staff, approver, member, cash, owed])
        await s.flush()
        product = SavingsProduct(name=f"Save {tag}", interest_rate=0, liability_account_id=owed.id)
        s.add(product)
        await s.flush()
        savings = SavingsAccount(
            member_id=member.id, savings_product_id=product.id, product_name=product.name,
            interest_rate=0, minimum_balance=0, liability_account_id=owed.id,
        )
        s.add(savings)
    built = World(
        engine=engine,
        tenant_id=tenant.id,
        staff={"X-Tenant-Slug": slug, "X-Tenant-Actor-ID": str(staff.id)},
        platform={"X-Platform-Actor-ID": str(admin.id)},
        member={"X-Tenant-Slug": slug, "X-Member-Actor-ID": str(member.id)},
        approver_id=approver.id,
        member_id=member.id,
        cash_id=cash.id,
        savings_id=savings.id,
    )
    try:
        async with lifespan(app):
            yield built
    finally:
        async with factory() as s, s.begin():
            await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
            await allow_ledger_cleanup(s)
            for statement in (
                "DELETE FROM savings_transactions WHERE savings_account_id = :savings",
                "DELETE FROM journal_lines WHERE account_id IN (:cash, :owed)",
                "DELETE FROM journal_entries e WHERE NOT EXISTS "
                "(SELECT 1 FROM journal_lines l WHERE l.journal_entry_id = e.id) "
                "AND e.posted_by = :staff",
                "DELETE FROM savings_accounts WHERE id = :savings",
                "DELETE FROM savings_products WHERE id = :product",
                "DELETE FROM audit_log",
                "DELETE FROM platform.audit_log",
                "DELETE FROM kyc_submissions WHERE member_id = :member",
                "DELETE FROM chart_of_accounts WHERE id IN (:cash, :owed) OR name LIKE 'Reply %'",
                "DELETE FROM members WHERE id = :member",
                "DELETE FROM tenant_users WHERE id IN (:staff, :approver) OR full_name LIKE 'Reply %'",
                "DELETE FROM platform.security_incidents WHERE title LIKE 'Reply %'",
                "DELETE FROM platform.tenants WHERE id = :tenant",
                "DELETE FROM platform.platform_users WHERE id = :admin",
            ):
                names = {
                    "savings": savings.id, "cash": cash.id, "owed": owed.id,
                    "staff": staff.id, "approver": approver.id, "product": product.id, "member": member.id,
                    "tenant": tenant.id, "admin": admin.id,
                }
                used = {k: v for k, v in names.items() if f":{k}" in statement}
                await s.execute(text(statement), used)
