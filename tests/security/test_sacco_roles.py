"""SACCO admin vs account manager.

Every write route a SACCO staff user can reach is listed here as admin-only or
open to both roles. A new write route fails the test until someone decides.
"""
from __future__ import annotations

import uuid

from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import app
from app.modules.iam.dependencies import get_current_tenant_admin, get_current_tenant_user
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _seed_tenant_user,
    operator_headers,
    tenant_db_override,
)

ADMIN_ONLY = {
    ("POST", "/staff"),
    ("PATCH", "/staff/{user_id}"),
    ("POST", "/staff/{user_id}/password-reset"),
    ("POST", "/support-access/requests/{request_id}/approve"),
    ("POST", "/support-access/requests/{request_id}/reject"),
    ("POST", "/support-access/sessions/{impersonation_id}/end"),
    ("POST", "/approvals"),
    ("POST", "/credit/products"),
    ("PATCH", "/credit/products/{product_id}"),
    ("POST", "/savings/products"),
    ("POST", "/shares/products"),
    ("POST", "/fees/types"),
    ("PATCH", "/fees/types/{fee_type_id}"),
    ("POST", "/fees/types/{fee_type_id}/confirm-charging"),
    ("POST", "/ledger/accounts"),
    ("PUT", "/organization/kyc"),
    ("PUT", "/members/kyc-requirements"),
}

BOTH_ROLES = {
    ("POST", "/approvals/{request_id}/approve"),
    ("POST", "/approvals/{request_id}/reject"),
    ("POST", "/approvals/{request_id}/cancel"),
    ("POST", "/ledger/journal-entries/submit"),
    ("POST", "/members"),
    ("POST", "/members/kyc-submissions/{submission_id}/approve"),
    ("POST", "/members/kyc-submissions/{submission_id}/reject"),
    ("POST", "/members/{member_id}/enable-portal-access"),
    ("POST", "/members/{member_id}/status-change"),
    ("POST", "/shares/accounts"),
    ("POST", "/shares/accounts/{account_id}/purchase"),
    ("POST", "/shares/accounts/{account_id}/redeem"),
    ("POST", "/savings/accounts"),
    ("POST", "/savings/accounts/{account_id}/deposit"),
    ("POST", "/savings/accounts/{account_id}/withdraw"),
    ("POST", "/credit/applications"),
    ("POST", "/credit/applications/{application_id}/withdraw"),
    ("POST", "/credit/applications/{application_id}/approve"),
    ("POST", "/credit/applications/{application_id}/reject"),
    ("POST", "/credit/applications/{application_id}/cancel"),
    ("POST", "/credit/loans/{application_id}/disburse"),
    ("POST", "/credit/loans/{loan_id}/repayments"),
    ("POST", "/credit/loans/{loan_id}/write-off"),
    ("POST", "/credit/loans/{loan_id}/recover"),
    ("POST", "/credit/applications/{application_id}/guarantors"),
    ("POST", "/credit/guarantors/{guarantor_id}/accept"),
    ("POST", "/credit/guarantors/{guarantor_id}/decline"),
    ("POST", "/credit/loans/{loan_id}/restructure"),
    ("POST", "/credit/payroll-batches"),
    ("POST", "/credit/payroll-batches/csv"),
    ("POST", "/credit/payroll-batches/{batch_id}/reject"),
    ("POST", "/fees/assessments"),
    ("POST", "/fees/collections"),
    ("POST", "/exports/members/{member_id}"),
    ("DELETE", "/exports/{export_id}"),
    ("POST", "/notifications/me/{event_id}/read"),
    ("PUT", "/notifications/me/preferences"),
}


def _uses(dependant: object, target: object) -> bool:
    return any(
        d.call is target or _uses(d, target)
        for d in dependant.dependencies  # type: ignore[attr-defined]
    )


def _staff_writes() -> dict[tuple[str, str], bool]:
    """(method, path) -> admin-only, for every write that needs a staff sign-in."""
    out = {}
    for route in app.routes:
        if isinstance(route, APIRoute) and _uses(route.dependant, get_current_tenant_user):
            for method in (route.methods or set()) - {"GET", "HEAD", "OPTIONS"}:
                out[(method, route.path)] = _uses(route.dependant, get_current_tenant_admin)
    return out


def test_every_staff_write_route_has_a_decided_role() -> None:
    writes = _staff_writes()
    assert {r for r, admin in writes.items() if admin} == ADMIN_ONLY
    assert {r for r, admin in writes.items() if not admin} == BOTH_ROLES


async def test_account_manager_is_refused_settings_but_can_work_with_members(
    test_engine: AsyncEngine,
) -> None:
    seeded = Seeded()
    try:
        manager = await _seed_tenant_user(
            test_engine, TEST_TENANT_SCHEMA, seeded=seeded, is_admin=False
        )
        admin = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        async with tenant_db_override(test_engine, TEST_TENANT_SCHEMA), _client() as c:
            body = {"required": {}}
            url = "/members/kyc-requirements"
            r = await c.put(url, json=body, headers=operator_headers(manager))
            assert r.status_code == 403, r.text
            r = await c.put(url, json=body, headers=operator_headers(admin))
            assert r.status_code == 200, r.text
            r = await c.post(
                "/members",
                json={"full_name": "M", "date_of_birth": "1990-01-01", "gender": "other",
                      "email": f"{uuid.uuid4().hex[:8]}@test.example"},
                headers=operator_headers(manager),
            )
            assert r.status_code == 201, r.text
    finally:
        await seeded.cleanup(test_engine)
