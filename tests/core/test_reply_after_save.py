"""A request says "done" only once its change is saved.

FastAPI runs the part of a dependency after ``yield`` either before or after the
reply is sent, depending on the dependency's scope. The session dependencies save
there, so they must run before. These tests use the real dependencies and look at
the database at the moment the reply starts, which an ordinary test client can't do.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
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


# ── The guard: no route may save after replying ───────────────────────────────


def _walk(dependant: Dependant) -> Iterator[Dependant]:
    for child in dependant.dependencies:
        yield child
        yield from _walk(child)


def test_every_route_finishes_its_dependencies_before_replying() -> None:
    generators = 0
    late: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for dep in _walk(route.dependant):
            if not (dep.is_gen_callable or dep.is_async_gen_callable):
                continue
            generators += 1
            if dep.computed_scope != "function":
                name = getattr(dep.call, "__name__", repr(dep.call))
                late.add(f"{sorted(route.methods)} {route.path}: {name}")
    # Several hundred today; none found would mean the walk itself is broken.
    assert generators > 200
    assert not late, (
        "These would save after the reply is sent. Use TenantDB, PlatformDB or "
        "TenantSchemaDB from app.core.db:\n" + "\n".join(sorted(late))
    )


# ── Requests against the real dependencies ────────────────────────────────────


@dataclass
class Reply:
    status: int = 0
    body: bytes = b""
    seen: Any = None  # what the database held when the reply started


Probe = Callable[[], Awaitable[Any]]


async def _call(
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


class _BrokenSave(AsyncSession):
    """Fails while saving. ``saved_first``: the save worked but the answer was lost."""

    saved_first = False

    async def commit(self) -> None:
        if self.saved_first:
            await super().commit()
        else:
            await self.flush()
            await self.rollback()
        raise OperationalError(f"COMMIT {SECRET}", {}, Exception(SECRET))


class _SavedButLost(_BrokenSave):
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
async def _world(engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[World]:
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
    world = World(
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
            yield world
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


@dataclass
class Write:
    path: str
    headers: dict[str, str]
    payload: dict[str, Any]
    row: tuple[str, str, object]  # table, column, value of the row it saves


def _writes(world: World) -> dict[str, Write]:
    tag = f"Reply {uuid.uuid4().hex[:8]}"
    email = f"reply-{uuid.uuid4().hex[:8]}@test.example"
    return {
        "tenant": Write(
            "/ledger/accounts",
            world.staff,
            {"name": tag, "account_type": "asset", "purpose": "cash"},
            (f"{SCHEMA}.chart_of_accounts", "name", tag),
        ),
        "platform": Write(
            "/platform/security/incidents",
            world.platform,
            {
                "title": tag, "severity": "low", "description": "x",
                "detected_at": "2026-12-01T00:00:00Z",
            },
            ("platform.security_incidents", "title", tag),
        ),
        "platform in a SACCO": Write(
            f"/platform/tenants/{world.tenant_id}/users",
            world.platform,
            {"email": email, "full_name": tag},
            (f"{SCHEMA}.tenant_users", "email", email),
        ),
        "member": Write(
            "/member/me/kyc",
            world.member,
            {"phone": "0700000000"},
            (f"{SCHEMA}.kyc_submissions", "member_id", world.member_id),
        ),
        # Saves in the route itself, before returning.
        "explicit": Write(
            "/platform/users",
            world.platform,
            {"email": email, "full_name": tag, "role": "support"},
            ("platform.platform_users", "email", email),
        ),
    }


KINDS = ["tenant", "platform", "platform in a SACCO", "member", "explicit"]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_change_is_there_when_the_reply_starts(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with _world(test_engine, monkeypatch) as world:
        write = _writes(world)[kind]
        reply = await _call(
            "POST", write.path, write.headers, write.payload,
            probe=lambda: world.count(*write.row),
        )
        assert reply.status == 201, reply.body
        assert reply.seen == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_a_failed_save_is_an_error_without_internals(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with _world(test_engine, monkeypatch) as world:
        write = _writes(world)[kind]
        monkeypatch.setattr(
            core_db,
            "AsyncSessionFactory",
            async_sessionmaker(test_engine, expire_on_commit=False, class_=_BrokenSave),
        )
        reply = await _call("POST", write.path, write.headers, write.payload)
        assert reply.status == 500
        assert SECRET.encode() not in reply.body
        assert json.loads(reply.body) == {
            "detail": "We couldn't confirm that this was saved. "
            "Reload the page to check before trying again.",
            "code": "save_unconfirmed",
        }
        assert await world.count(*write.row) == 0


@pytest.mark.parametrize("broken", [_BrokenSave, _SavedButLost])
async def test_trying_a_deposit_again_after_a_failed_save_records_it_once(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, broken: type[AsyncSession]
) -> None:
    async with _world(test_engine, monkeypatch) as world:
        path = f"/savings/accounts/{world.savings_id}/deposit"
        payload = {
            "amount": "5000",
            "payment_account_id": str(world.cash_id),
            "idempotency_key": f"reply-{uuid.uuid4().hex}",
        }
        working = core_db.AsyncSessionFactory
        monkeypatch.setattr(
            core_db,
            "AsyncSessionFactory",
            async_sessionmaker(test_engine, expire_on_commit=False, class_=broken),
        )
        assert (await _call("POST", path, world.staff, payload)).status == 500
        monkeypatch.setattr(core_db, "AsyncSessionFactory", working)
        assert (await _call("POST", path, world.staff, payload)).status == 201

        rows = (f"{SCHEMA}.savings_transactions", "savings_account_id", world.savings_id)
        assert await world.count(*rows) == 1
        assert await world.count(f"{SCHEMA}.journal_lines", "account_id", world.cash_id) == 1


# ── Saving halfway through a request ──────────────────────────────────────────


async def test_a_payroll_batch_is_applied_in_full_when_approved(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Payroll saves after every line. The session must still be looking at the
    SACCO's own tables afterwards, or the second line and the approval fail."""
    from tests.modules.credit.test_service import (
        _cleanup,
        _make_disbursed_loan,
        _setup_disbursement_accounts,
    )

    async with _world(test_engine, monkeypatch) as world:
        try:
            accounts = await _setup_disbursement_accounts(test_engine)
            loan = await _make_disbursed_loan(test_engine, accounts, "flat")
            batch = await _call(
                "POST",
                "/credit/payroll-batches",
                world.staff,
                {
                    "rows": [
                        {"member_id": str(loan.member_id), "amount": "300"},
                        {"member_id": str(loan.member_id), "amount": "200"},
                    ],
                    "clearing_account_id": str(accounts["disbursement_account"]),
                    "idempotency_key": uuid.uuid4().hex,
                },
            )
            assert batch.status == 201, batch.body
            made = json.loads(batch.body)
            approver = {**world.staff, "X-Tenant-Actor-ID": str(world.approver_id)}
            reply = await _call(
                "POST", f"/approvals/{made['approval_request_id']}/approve", approver, {}
            )
            assert reply.status == 200, reply.body
            assert json.loads(reply.body)["status"] == "executed", reply.body
            lines = (f"{SCHEMA}.payroll_batch_lines", "payroll_batch_id", uuid.UUID(made["id"]))
            assert await world.count(*lines) == 2
            async with test_engine.connect() as conn:
                states = await conn.execute(
                    text(
                        f"SELECT status, error_reason FROM {SCHEMA}.payroll_batch_lines "  # noqa: S608
                        "WHERE payroll_batch_id = :b"
                    ),
                    {"b": made["id"]},
                )
                assert [tuple(r) for r in states] == [("applied", None)] * 2
        finally:
            await _cleanup(test_engine)
