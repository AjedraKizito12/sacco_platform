"""The API assigns codes and references, and refuses ledgers that don't apply."""
from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

from app.core.db import get_tenant_session
from app.main import app, lifespan
from tests.ledger_lock import allow_ledger_cleanup

SCHEMA = "tenant_test"


@pytest.fixture
async def client(test_engine: AsyncEngine, tenant_actor_id: uuid.UUID):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_tenant_session] = _override
    async with lifespan(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.headers["X-Tenant-Slug"] = "test-tenant"
        c.headers["X-Tenant-Actor-ID"] = str(tenant_actor_id)
        yield c
    app.dependency_overrides.pop(get_tenant_session, None)
    async with factory() as session:
        await session.execute(text(f"SET search_path TO {SCHEMA}, platform"))
        await allow_ledger_cleanup(session)
        for table in (
            "savings_transactions", "savings_accounts", "savings_products", "members",
            "fee_types", "journal_lines", "journal_entries", "chart_of_accounts",
        ):
            await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        await session.commit()


async def _account(client, name: str, account_type: str, purpose: str, **extra) -> dict:
    resp = await client.post(
        "/ledger/accounts",
        json={"name": name, "account_type": account_type, "purpose": purpose, **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_accounts_get_the_next_free_code(client):
    first = await _account(client, "Cash", "asset", "cash")
    second = await _account(client, "Loans", "asset", "loan_receivable")
    child = await _account(client, "Till", "asset", "cash", parent_id=first["id"])
    assert int(second["code"]) == int(first["code"]) + 100
    assert int(child["code"]) == int(first["code"]) + 10
    assert "cash_payment" in child["usable_for"]
    assert "cash_payment" not in second["usable_for"]


async def test_account_creation_is_refused_when_it_makes_no_sense(client):
    cash = await _account(client, "Cash", "asset", "cash")
    for body, status in (
        ({"name": "cash", "account_type": "asset", "purpose": "cash"}, 409),
        ({"name": "Odd", "account_type": "income", "purpose": "cash"}, 400),
        ({"name": "Odd", "account_type": "income", "parent_id": cash["id"]}, 400),
    ):
        resp = await client.post("/ledger/accounts", json=body)
        assert resp.status_code == status, resp.text


async def test_manual_entries_get_their_own_reference(client):
    cash = await _account(client, "Cash", "asset", "cash")
    income = await _account(client, "Fees", "income", "fee_income")
    refs = []
    for _ in range(2):
        resp = await client.post(
            "/ledger/journal-entries/submit",
            json={
                "description": "Adjustment",
                "idempotency_key": uuid.uuid4().hex,
                "lines": [
                    {"account_id": cash["id"], "debit_amount": "10"},
                    {"account_id": income["id"], "credit_amount": "10"},
                ],
            },
        )
        assert resp.status_code == 202, resp.text
        refs.append(resp.json()["reference"])
    assert all(re.fullmatch(r"JV-\d{6}-\d{6}", r) for r in refs)
    assert refs[0] != refs[1]


async def test_fee_type_code_is_made_from_the_name(client):
    income = await _account(client, "Fees", "income", "fee_income")
    receivable = await _account(client, "Fees due", "asset", "fee_receivable")
    body = {
        "name": "Late payment penalty",
        "applicable_to": "loan",
        "amount": "5000",
        "currency": "UGX",
        "trigger_kind": "manual",
        "gl_income_account_code": income["code"],
        "gl_receivable_account_code": receivable["code"],
    }
    resp = await client.post("/fees/types", json=body)
    assert resp.status_code == 201, resp.text
    assert resp.json()["code"] == "LATE_PAYMENT_PENALTY"

    resp = await client.post("/fees/types", json={**body, "name": "Late payment: penalty"})
    assert resp.json()["code"] == "LATE_PAYMENT_PENALTY_2"
    assert (await client.post("/fees/types", json=body)).status_code == 409

    swapped = {**body, "name": "Swapped", "gl_income_account_code": receivable["code"]}
    assert (await client.post("/fees/types", json=swapped)).status_code == 400


async def test_deposit_into_the_wrong_ledger_is_refused(client):
    cash = await _account(client, "Cash", "asset", "cash")
    loans = await _account(client, "Loans", "asset", "loan_receivable")
    savings = await _account(client, "Savings", "liability", "member_savings")

    refused = await client.post(
        "/savings/products",
        json={"name": "P", "interest_rate": "5", "liability_account_id": cash["id"]},
    )
    assert refused.status_code == 400, refused.text
    product = await client.post(
        "/savings/products",
        json={"name": "P", "interest_rate": "5", "liability_account_id": savings["id"]},
    )
    member = await client.post(
        "/members",
        json={"full_name": "A B", "date_of_birth": "1990-05-15", "gender": "female"},
    )
    account = await client.post(
        "/savings/accounts",
        json={"member_id": member.json()["id"], "savings_product_id": product.json()["id"]},
    )
    url = f"/savings/accounts/{account.json()['id']}"

    async def deposit(ledger: dict):
        return await client.post(
            f"{url}/deposit",
            json={
                "amount": "100",
                "payment_account_id": ledger["id"],
                "idempotency_key": uuid.uuid4().hex,
            },
        )

    bad = await deposit(loans)
    assert bad.status_code == 400
    assert "can't be used for a cash or bank payment" in bad.json()["detail"]
    assert (await client.get(f"{url}/transactions")).json() == []
    assert (await deposit(cash)).status_code == 201
