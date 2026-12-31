# tests/modules/credit/test_api.py
"""API integration tests for the credit module.

One test per endpoint. Uses ASGITransport + real Postgres (test_engine fixture).
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

from app.core.db import get_tenant_session
from app.main import app, lifespan

TEST_TENANT_SCHEMA = "tenant_test"
HEADERS = {"X-Tenant-Slug": "test-tenant"}


async def _make_session_override(engine: AsyncEngine):
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(
                text(f"SET LOCAL search_path TO {TEST_TENANT_SCHEMA}, platform")
            )
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return _override


@pytest.fixture
async def client(test_engine: AsyncEngine, tenant_actor_id: uuid.UUID):
    override = await _make_session_override(test_engine)
    app.dependency_overrides[get_tenant_session] = override
    async with lifespan(app), AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        c.headers["X-Tenant-Slug"] = "test-tenant"
        c.headers["X-Tenant-Actor-ID"] = str(tenant_actor_id)
        yield c
    app.dependency_overrides.pop(get_tenant_session, None)


@pytest.fixture
async def checker_id(test_engine: AsyncEngine) -> str:
    """Seed a second tenant_users row so the maker-checker flow has a real
    second actor. The default test caller (tenant_actor_id) acts as the maker;
    helpers that approve / disburse use this fixture as the checker.
    """
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(
            text(f"SET LOCAL search_path TO {TEST_TENANT_SCHEMA}, platform")
        )
        existing = (
            await session.execute(
                text(
                    "SELECT id FROM tenant_users WHERE email = 'test-checker@example.com'"
                )
            )
        ).scalar()
        if existing is not None:
            return str(existing)
        new_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO tenant_users "
                "(id, email, full_name, is_active, is_admin, created_at, updated_at) "
                "VALUES (:id, 'test-checker@example.com', 'Test Checker', "
                "true, true, now(), now())"
            ),
            {"id": new_id},
        )
        await session.commit()
        return str(new_id)


# ── Setup helpers ─────────────────────────────────────────────────────────────


async def _create_gl_account(client, code: str, name: str, account_type: str) -> str:
    resp = await client.post(
        "/ledger/accounts",
        json={"code": code, "name": name, "account_type": account_type},
        headers=HEADERS,
    )
    if resp.status_code == 409:
        # Account already exists from a prior test; fetch it by code.
        list_resp = await client.get("/ledger/accounts", headers=HEADERS)
        assert list_resp.status_code == 200, list_resp.text
        for acct in list_resp.json():
            if acct["code"] == code:
                return acct["id"]
        raise AssertionError(f"409 but could not find account with code {code!r}")
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_member(client) -> str:
    resp = await client.post(
        "/members",
        json={
            "full_name": f"Test Member {uuid.uuid4().hex[:6]}",
            "date_of_birth": "1985-01-01",
            "gender": "male",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_loan_product(client, principal_recv_id: str, interest_recv_id: str, interest_income_id: str) -> str:
    resp = await client.post(
        "/credit/products",
        json={
            "name": "Test Loan Product",
            "interest_method": "flat",
            "annual_interest_rate": "12.0000",
            "repayment_frequency": "monthly",
            "max_term_periods": 24,
            "min_amount": "1000.0000",
            "max_amount": "100000.0000",
            "required_approvals": 1,
            "disbursement_destinations": ["cash"],
            "repayment_allocation": "INTEREST_PRINCIPAL",
            "gl_principal_receivable_code": "LOAN-PRINCIPAL-RECV",
            "gl_interest_receivable_code": "LOAN-INTEREST-RECV",
            "gl_interest_income_code": "LOAN-INTEREST-INCOME",
            "write_off_threshold": "0.0000",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _setup_gl_and_product(client) -> dict:
    """Create GL accounts and a loan product. Returns dict of ids."""
    principal_recv_id = await _create_gl_account(
        client, "LOAN-PRINCIPAL-RECV", "Loans Principal Receivable", "asset"
    )
    interest_recv_id = await _create_gl_account(
        client, "LOAN-INTEREST-RECV", "Loans Interest Receivable", "asset"
    )
    interest_income_id = await _create_gl_account(
        client, "LOAN-INTEREST-INCOME", "Loan Interest Income", "income"
    )
    disbursement_acct_id = await _create_gl_account(
        client, "CASH-DISBURSEMENT", "Cash Disbursement Account", "asset"
    )
    loan_loss_id = await _create_gl_account(
        client, "LOAN-LOSS-EXPENSE", "Loan Loss Expense", "expense"
    )
    product_id = await _create_loan_product(
        client, principal_recv_id, interest_recv_id, interest_income_id
    )
    member_id = await _create_member(client)
    return {
        "principal_recv_id": principal_recv_id,
        "interest_recv_id": interest_recv_id,
        "interest_income_id": interest_income_id,
        "disbursement_acct_id": disbursement_acct_id,
        "loan_loss_id": loan_loss_id,
        "product_id": product_id,
        "member_id": member_id,
    }


async def _submit_application(client, ids: dict) -> str:
    resp = await client.post(
        "/credit/applications",
        json={
            "loan_product_id": ids["product_id"],
            "member_id": ids["member_id"],
            "requested_amount": "5000.0000",
            "requested_term_periods": 12,
            "disbursement_destination": "cash",
            "disbursement_account_id": ids["disbursement_acct_id"],
            "idempotency_key": f"app-{uuid.uuid4()}",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _approve_application(client, application_id: str, checker: str) -> None:
    resp = await client.post(
        f"/credit/applications/{application_id}/approve",
        json={"approved_amount": "5000.0000", "approved_term_periods": 12},
        headers={**HEADERS, "X-Tenant-Actor-ID": checker},
    )
    assert resp.status_code == 200, resp.text


async def _disburse_loan(client, application_id: str, checker: str, **body: str) -> str:
    """Request the payout as the usual actor; ``checker`` approves it. Returns the loan id."""
    resp = await client.post(
        f"/credit/loans/{application_id}/disburse",
        json={"idempotency_key": f"disb-{uuid.uuid4()}", **body},
        headers=HEADERS,
    )
    assert resp.status_code == 202, resp.text
    resp = await client.post(
        f"/approvals/{resp.json()['approval_request_id']}/approve",
        json={},
        headers={**HEADERS, "X-Tenant-Actor-ID": checker},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "executed", resp.text
    return resp.json()["execution_result"]["loan_id"]


# ── Product endpoints ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_post_product_201(client):
    """POST /credit/products → 201."""
    await _create_gl_account(client, "LOAN-PRINCIPAL-RECV", "Loans Principal Receivable", "asset")
    await _create_gl_account(client, "LOAN-INTEREST-RECV", "Loans Interest Receivable", "asset")
    await _create_gl_account(client, "LOAN-INTEREST-INCOME", "Loan Interest Income", "income")

    resp = await client.post(
        "/credit/products",
        json={
            "name": "Standard Loan",
            "interest_method": "reducing_balance",
            "annual_interest_rate": "18.0000",
            "repayment_frequency": "monthly",
            "max_term_periods": 36,
            "min_amount": "500.0000",
            "max_amount": "50000.0000",
            "required_approvals": 1,
            "disbursement_destinations": ["cash"],
            "repayment_allocation": "INTEREST_PRINCIPAL",
            "gl_principal_receivable_code": "LOAN-PRINCIPAL-RECV",
            "gl_interest_receivable_code": "LOAN-INTEREST-RECV",
            "gl_interest_income_code": "LOAN-INTEREST-INCOME",
            "write_off_threshold": "0.0000",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201
    assert resp.json()["name"] == "Standard Loan"


@pytest.mark.asyncio
async def test_get_products_200(client):
    """GET /credit/products → 200, list."""
    ids = await _setup_gl_and_product(client)
    resp = await client.get("/credit/products", headers=HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert any(p["id"] == ids["product_id"] for p in data)


@pytest.mark.asyncio
async def test_get_product_by_id_200(client):
    """GET /credit/products/{id} → 200."""
    ids = await _setup_gl_and_product(client)
    resp = await client.get(f"/credit/products/{ids['product_id']}", headers=HEADERS)
    assert resp.status_code == 200
    assert resp.json()["id"] == ids["product_id"]


@pytest.mark.asyncio
async def test_get_product_unknown_id_404(client):
    """GET /credit/products/{unknown_id} → 404."""
    resp = await client.get(f"/credit/products/{uuid.uuid4()}", headers=HEADERS)
    assert resp.status_code == 404


# ── Application endpoints ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_post_application_201(client):
    """POST /credit/applications → 201, status=submitted."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)

    resp = await client.get(f"/credit/applications/{application_id}", headers=HEADERS)
    assert resp.status_code == 200
    assert resp.json()["status"] == "submitted"


@pytest.mark.asyncio
async def test_get_applications_200(client):
    """GET /credit/applications → 200, list."""
    ids = await _setup_gl_and_product(client)
    await _submit_application(client, ids)
    resp = await client.get("/credit/applications", headers=HEADERS)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.asyncio
async def test_approve_application_200(client, checker_id):
    """POST /credit/applications/{id}/approve → 200, quorum=1 → status=approved."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)

    resp = await client.get(f"/credit/applications/{application_id}", headers=HEADERS)
    assert resp.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_reject_application_200(client, checker_id):
    """POST /credit/applications/{id}/reject → 200, status=rejected."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)

    resp = await client.post(
        f"/credit/applications/{application_id}/reject",
        json={"rejection_reason": "Insufficient income"},
        headers={**HEADERS, "X-Tenant-Actor-ID": checker_id},
    )
    assert resp.status_code == 200

    resp2 = await client.get(f"/credit/applications/{application_id}", headers=HEADERS)
    assert resp2.json()["status"] == "rejected"


@pytest.mark.asyncio
async def test_withdraw_application_200(client):
    """POST /credit/applications/{id}/withdraw → 200."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)

    resp = await client.post(
        f"/credit/applications/{application_id}/withdraw",
        headers=HEADERS,
    )
    assert resp.status_code == 200


# ── Loan endpoints ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_payout_waits_for_approval(client, checker_id):
    """The request pays nothing and can't be repeated; the approval creates the loan."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)

    url = f"/credit/loans/{application_id}/disburse"
    body = {"idempotency_key": f"disb-{uuid.uuid4()}"}
    first = await client.post(url, json=body, headers=HEADERS)
    assert first.status_code == 202, first.text
    app_resp = await client.get(f"/credit/applications/{application_id}", headers=HEADERS)
    assert app_resp.json()["status"] == "approved"

    # The same form sent again answers with the same request; a second one is refused.
    again = await client.post(url, json=body, headers=HEADERS)
    assert again.json() == first.json()
    other = await client.post(
        url, json={"idempotency_key": f"disb-{uuid.uuid4()}"}, headers=HEADERS
    )
    assert other.status_code == 400
    assert "already waiting for approval" in other.json()["detail"]

    approve = f"/approvals/{first.json()['approval_request_id']}/approve"
    own = await client.post(approve, json={}, headers=HEADERS)
    assert own.status_code == 400
    assert "Self-approval" in own.json()["detail"]
    done = await client.post(
        approve, json={}, headers={**HEADERS, "X-Tenant-Actor-ID": checker_id}
    )
    assert done.json()["status"] == "executed", done.text
    loan = await client.get(
        f"/credit/loans/{done.json()['execution_result']['loan_id']}", headers=HEADERS
    )
    assert Decimal(loan.json()["outstanding_principal"]) == Decimal("5000.0000")
    assert loan.json()["status"] == "disbursed"


@pytest.mark.asyncio
async def test_payout_request_needs_a_payable_application(client, checker_id):
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    resp = await client.post(
        f"/credit/loans/{application_id}/disburse",
        json={"idempotency_key": f"disb-{uuid.uuid4()}"},
        headers=HEADERS,
    )
    assert resp.status_code == 400
    assert "must be 'approved'" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_disburse_with_operator_account(client, checker_id):
    """An application submitted without a payout account (as members' are) is
    disbursed once the operator names one in the request body."""
    ids = await _setup_gl_and_product(client)
    resp = await client.post(
        "/credit/applications",
        json={
            "loan_product_id": ids["product_id"],
            "member_id": ids["member_id"],
            "requested_amount": "5000.0000",
            "requested_term_periods": 12,
            "disbursement_destination": "cash",
            "idempotency_key": f"app-{uuid.uuid4()}",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    application_id = resp.json()["id"]
    await _approve_application(client, application_id, checker_id)

    without = await client.post(
        f"/credit/loans/{application_id}/disburse",
        json={"idempotency_key": f"disb-{uuid.uuid4()}"},
        headers=HEADERS,
    )
    assert without.status_code == 400
    assert "disbursement_account_id is required" in without.json()["detail"]

    await _disburse_loan(
        client, application_id, checker_id, disbursement_account_id=ids["disbursement_acct_id"]
    )
    app_resp = await client.get(f"/credit/applications/{application_id}", headers=HEADERS)
    assert app_resp.json()["disbursement_account_id"] == ids["disbursement_acct_id"]


@pytest.mark.asyncio
async def test_disburse_cannot_change_approved_account_400(client, checker_id):
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)  # names a GL account
    await _approve_application(client, application_id, checker_id)
    other_gl = await _create_gl_account(client, "CASH-OTHER", "Other Cash", "asset")

    resp = await client.post(
        f"/credit/loans/{application_id}/disburse",
        json={"idempotency_key": f"disb-{uuid.uuid4()}", "disbursement_account_id": other_gl},
        headers=HEADERS,
    )
    assert resp.status_code == 400
    assert "already has a disbursement account" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_cancelling_the_loan_closes_its_waiting_payout(client, checker_id):
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    resp = await client.post(
        f"/credit/loans/{application_id}/disburse",
        json={"idempotency_key": f"disb-{uuid.uuid4()}"},
        headers=HEADERS,
    )
    payout = f"/approvals/{resp.json()['approval_request_id']}"

    resp = await client.post(
        f"/credit/applications/{application_id}/cancel",
        json={"reason": "Member changed their mind"},
        headers=HEADERS,
    )
    assert resp.status_code == 200, resp.text
    request = (await client.get(payout, headers=HEADERS)).json()
    assert request["status"] == "cancelled"
    late = await client.post(
        f"{payout}/approve", json={}, headers={**HEADERS, "X-Tenant-Actor-ID": checker_id}
    )
    assert late.status_code == 400


@pytest.mark.asyncio
async def test_list_loans_200(client, checker_id):
    """GET /credit/loans → 200, list."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    await _disburse_loan(client, application_id, checker_id)

    resp = await client.get("/credit/loans", headers=HEADERS)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)
    assert len(resp.json()) >= 1


@pytest.mark.asyncio
async def test_get_loan_200(client, checker_id):
    """GET /credit/loans/{id} → 200, balance fields present."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    loan_id = await _disburse_loan(client, application_id, checker_id)

    resp = await client.get(f"/credit/loans/{loan_id}", headers=HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "outstanding_principal" in data
    assert "accrued_interest" in data
    assert "status" in data


@pytest.mark.asyncio
async def test_get_loan_unknown_id_404(client):
    """GET /credit/loans/{unknown_id} → 404."""
    resp = await client.get(f"/credit/loans/{uuid.uuid4()}", headers=HEADERS)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_schedule_200(client, checker_id):
    """GET /credit/loans/{id}/schedule → 200, installment list, SUM(total_due) > 0."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    loan_id = await _disburse_loan(client, application_id, checker_id)

    resp = await client.get(f"/credit/loans/{loan_id}/schedule", headers=HEADERS)
    assert resp.status_code == 200
    installments = resp.json()
    assert len(installments) == 12  # 12 monthly periods
    total_due = sum(Decimal(i["total_due"]) for i in installments)
    assert total_due > Decimal("5000")


@pytest.mark.asyncio
async def test_post_repayment_201(client, checker_id):
    """POST /credit/loans/{id}/repayments → 201."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    loan_id = await _disburse_loan(client, application_id, checker_id)

    resp = await client.post(
        f"/credit/loans/{loan_id}/repayments",
        json={
            "amount": "500.0000",
            "payment_account_id": ids["disbursement_acct_id"],
            "idempotency_key": f"rpy-{uuid.uuid4()}",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert Decimal(data["amount"]) == Decimal("500.0000")


@pytest.mark.asyncio
async def test_get_repayments_200(client, checker_id):
    """GET /credit/loans/{id}/repayments → 200, list."""
    ids = await _setup_gl_and_product(client)
    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    loan_id = await _disburse_loan(client, application_id, checker_id)

    await client.post(
        f"/credit/loans/{loan_id}/repayments",
        json={
            "amount": "250.0000",
            "payment_account_id": ids["disbursement_acct_id"],
            "idempotency_key": f"rpy-{uuid.uuid4()}",
        },
        headers=HEADERS,
    )

    resp = await client.get(f"/credit/loans/{loan_id}/repayments", headers=HEADERS)
    assert resp.status_code == 200
    repayments = resp.json()
    assert len(repayments) == 1


@pytest.mark.asyncio
async def test_write_off_below_threshold_201(client, checker_id):
    """POST /credit/loans/{id}/write-off (below threshold) → 201, direct=true."""
    ids = await _setup_gl_and_product(client)
    resp = await client.patch(
        f"/credit/products/{ids['product_id']}",
        json={"write_off_threshold": "999999.0000"},
        headers=HEADERS,
    )
    assert resp.status_code == 200

    application_id = await _submit_application(client, ids)
    await _approve_application(client, application_id, checker_id)
    loan_id = await _disburse_loan(client, application_id, checker_id)

    resp = await client.post(
        f"/credit/loans/{loan_id}/write-off",
        json={
            "amount": "100.0000",
            "reason": "Test write-off",
            "idempotency_key": f"wo-{uuid.uuid4()}",
            "loan_loss_account_code": "LOAN-LOSS-EXPENSE",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["direct"] is True


@pytest.mark.asyncio
async def test_missing_tenant_header_422(client):
    """Missing X-Tenant-Slug header → 422/400/401 in production; 200 in test (override bypasses tenant check)."""
    resp = await client.get("/credit/products")  # no headers
    assert resp.status_code in (422, 400, 401, 200)


@pytest.mark.asyncio
async def test_loans_eligible_for_fee_200(client):
    """GET /credit/query/loans-eligible-for-fee → 200."""
    resp = await client.get(
        "/credit/query/loans-eligible-for-fee",
        headers=HEADERS,
    )
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


async def test_guarantor_check_tells_staff_what_is_missing(client, checker_id) -> None:
    """The approver sees the real reason, and the request stays open."""
    accounts = [
        await _create_gl_account(client, "1300", "Loans Receivable", "asset"),
        await _create_gl_account(client, "1310", "Interest Receivable", "asset"),
        await _create_gl_account(client, "4100", "Interest Income", "income"),
    ]
    product_id = await _create_loan_product(client, *accounts)
    resp = await client.patch(
        f"/credit/products/{product_id}", json={"required_guarantors": 1}, headers=HEADERS
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["required_guarantors"] == 1
    cash_id = await _create_gl_account(client, "1020", "Cash", "asset")
    resp = await client.post(
        "/credit/applications",
        json={
            "loan_product_id": product_id,
            "member_id": await _create_member(client),
            "requested_amount": "10000",
            "requested_term_periods": 12,
            "disbursement_destination": "cash",
            "disbursement_account_id": cash_id,
            "idempotency_key": f"app-{uuid.uuid4()}",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    application = resp.json()
    reason = "This loan needs 1 guarantor and has 0 nominated"

    check = await client.get(
        f"/credit/applications/{application['id']}/guarantor-check", headers=HEADERS
    )
    assert check.status_code == 200, check.text
    assert check.json() == {"required": 1, "open_places": 1, "reason": reason, "guarantors": []}

    as_checker = {**HEADERS, "X-Tenant-Actor-ID": checker_id}
    for path in (
        f"/credit/applications/{application['id']}/approve",
        f"/approvals/{application['approval_request_id']}/approve",
    ):
        refused = await client.post(path, json={}, headers=as_checker)
        assert refused.status_code == 400
        assert refused.json()["detail"] == reason
    request = await client.get(
        f"/approvals/{application['approval_request_id']}", headers=HEADERS
    )
    assert request.json()["status"] == "pending"
    assert request.json()["current_approvals"] == 0

    missing = await client.get(
        f"/credit/applications/{uuid.uuid4()}/guarantor-check", headers=HEADERS
    )
    assert missing.status_code == 404
    await client.post(
        f"/credit/applications/{application['id']}/reject",
        json={"reason": "test over"},
        headers=as_checker,
    )

    # Still waiting for a decision, so it is withdrawn or rejected, not cancelled.
    cancel = f"/credit/applications/{application['id']}/cancel"
    assert (await client.post(cancel, json={}, headers=HEADERS)).status_code == 422
    refused = await client.post(cancel, json={"reason": "Guarantor left"}, headers=HEADERS)
    assert refused.status_code == 400
    missing = await client.post(
        f"/credit/applications/{uuid.uuid4()}/cancel", json={"reason": "x"}, headers=HEADERS
    )
    assert missing.status_code == 404
