"""A request says "done" only once its change is saved.

FastAPI runs the part of a dependency after ``yield`` either before or after the
reply is sent, depending on the dependency's scope. The session dependencies save
there, so they must run before. These tests use the real dependencies and look at
the database at the moment the reply starts, which an ordinary test client can't do.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import app.core.db as core_db
from app.main import app
from tests.live_app import SCHEMA, SECRET, BrokenSave, SavedButLost, World, call, world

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
class Write:
    path: str
    headers: dict[str, str]
    payload: dict[str, Any]
    row: tuple[str, str, object]  # table, column, value of the row it saves


def _writes(sacco: World) -> dict[str, Write]:
    tag = f"Reply {uuid.uuid4().hex[:8]}"
    email = f"reply-{uuid.uuid4().hex[:8]}@test.example"
    return {
        "tenant": Write(
            "/ledger/accounts",
            sacco.staff,
            {"name": tag, "account_type": "asset", "purpose": "cash"},
            (f"{SCHEMA}.chart_of_accounts", "name", tag),
        ),
        "platform": Write(
            "/platform/security/incidents",
            sacco.platform,
            {
                "title": tag, "severity": "low", "description": "x",
                "detected_at": "2026-12-01T00:00:00Z",
            },
            ("platform.security_incidents", "title", tag),
        ),
        "platform in a SACCO": Write(
            f"/platform/tenants/{sacco.tenant_id}/users",
            sacco.platform,
            {"email": email, "full_name": tag},
            (f"{SCHEMA}.tenant_users", "email", email),
        ),
        "member": Write(
            "/member/me/kyc",
            sacco.member,
            {"phone": "0700000000"},
            (f"{SCHEMA}.kyc_submissions", "member_id", sacco.member_id),
        ),
        # Saves in the route itself, before returning.
        "explicit": Write(
            "/platform/users",
            sacco.platform,
            {"email": email, "full_name": tag, "role": "support"},
            ("platform.platform_users", "email", email),
        ),
    }


KINDS = ["tenant", "platform", "platform in a SACCO", "member", "explicit"]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_change_is_there_when_the_reply_starts(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        write = _writes(sacco)[kind]
        reply = await call(
            "POST", write.path, write.headers, write.payload,
            probe=lambda: sacco.count(*write.row),
        )
        assert reply.status == 201, reply.body
        assert reply.seen == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_a_failed_save_is_an_error_without_internals(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        write = _writes(sacco)[kind]
        monkeypatch.setattr(
            core_db,
            "AsyncSessionFactory",
            async_sessionmaker(test_engine, expire_on_commit=False, class_=BrokenSave),
        )
        reply = await call("POST", write.path, write.headers, write.payload)
        assert reply.status == 500
        assert SECRET.encode() not in reply.body
        assert json.loads(reply.body) == {
            "detail": "We couldn't confirm that this was saved. "
            "Reload the page to check before trying again.",
            "code": "save_unconfirmed",
        }
        assert await sacco.count(*write.row) == 0


@pytest.mark.parametrize("broken", [BrokenSave, SavedButLost])
async def test_trying_a_deposit_again_after_a_failed_save_records_it_once(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, broken: type[AsyncSession]
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        path = f"/savings/accounts/{sacco.savings_id}/deposit"
        payload = {
            "amount": "5000",
            "payment_account_id": str(sacco.cash_id),
            "idempotency_key": f"reply-{uuid.uuid4().hex}",
        }
        working = core_db.AsyncSessionFactory
        monkeypatch.setattr(
            core_db,
            "AsyncSessionFactory",
            async_sessionmaker(test_engine, expire_on_commit=False, class_=broken),
        )
        assert (await call("POST", path, sacco.staff, payload)).status == 500
        monkeypatch.setattr(core_db, "AsyncSessionFactory", working)
        assert (await call("POST", path, sacco.staff, payload)).status == 201

        rows = (f"{SCHEMA}.savings_transactions", "savings_account_id", sacco.savings_id)
        assert await sacco.count(*rows) == 1
        assert await sacco.count(f"{SCHEMA}.journal_lines", "account_id", sacco.cash_id) == 1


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

    async with world(test_engine, monkeypatch) as sacco:
        try:
            accounts = await _setup_disbursement_accounts(test_engine)
            loan = await _make_disbursed_loan(test_engine, accounts, "flat")
            batch = await call(
                "POST",
                "/credit/payroll-batches",
                sacco.staff,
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
            approver = {**sacco.staff, "X-Tenant-Actor-ID": str(sacco.approver_id)}
            reply = await call(
                "POST", f"/approvals/{made['approval_request_id']}/approve", approver, {}
            )
            assert reply.status == 200, reply.body
            assert json.loads(reply.body)["status"] == "executed", reply.body
            lines = (f"{SCHEMA}.payroll_batch_lines", "payroll_batch_id", uuid.UUID(made["id"]))
            assert await sacco.count(*lines) == 2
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
