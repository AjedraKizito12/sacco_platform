"""Which permission every SACCO staff route needs, reads and exports included.

A new route, or a changed permission, fails the test until it is written here.
What each starting role can do over HTTP is in test_staff_permissions.py.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from fastapi.routing import APIRoute

from app.main import app
from app.modules.iam.dependencies import RequiresPermission, get_current_tenant_user
from app.modules.iam.permissions import (
    ACCOUNT_LIST,
    ADMIN_ONLY,
    ADMIN_PERMISSIONS,
    ALL,
    APPROVALS,
    AREAS,
    BY_KEY,
    CATALOGUE,
    STARTING_ROLES,
    with_needed,
)
from app.modules.maker_checker.registry import (
    approval_registry,
    approval_terms_registry,
    operation_type_permissions,
    request_permissions,
)

# Open to anyone signed in as staff. Each limits itself: own notifications and own
# or permitted approvals, the two-approver amount (a number), and search, which
# leaves out records the person may not view.
ANY_STAFF: set[str] = set()

# Several permissions mean any one of them.
ROUTES: dict[tuple[str, str], set[str]] = {
    ("POST", "/approvals"): {"settings.raise_request"},
    ("GET", "/approvals/settings"): ANY_STAFF,
    ("PUT", "/approvals/settings"): {"settings.approval_rules"},
    ("GET", "/approvals"): ANY_STAFF,
    ("GET", "/approvals/{request_id}"): ANY_STAFF,
    ("POST", "/approvals/{request_id}/approve"): set(APPROVALS),
    ("POST", "/approvals/{request_id}/reject"): set(APPROVALS),
    ("POST", "/approvals/{request_id}/cancel"): ANY_STAFF,
    ("POST", "/ledger/accounts"): {"ledger.manage_accounts"},
    ("GET", "/ledger/accounts"): set(ACCOUNT_LIST),
    ("GET", "/ledger/accounts/{account_id}"): {"ledger.view"},
    ("POST", "/ledger/journal-entries/submit"): {"ledger.journal_request"},
    ("GET", "/ledger/journal-entries"): {"ledger.view"},
    ("GET", "/ledger/journal-entries/{entry_id}"): {"ledger.view"},
    ("POST", "/members"): {"members.register"},
    ("GET", "/members"): {"members.view"},
    ("GET", "/members/kyc-requirements"): {"members.view", "settings.organization"},
    ("PUT", "/members/kyc-requirements"): {"settings.organization"},
    ("GET", "/members/kyc-submissions"): {"members.view"},
    ("GET", "/members/kyc-submissions/{submission_id}"): {"members.view"},
    ("POST", "/members/kyc-submissions/{submission_id}/approve"): {"members.review_kyc"},
    ("POST", "/members/kyc-submissions/{submission_id}/reject"): {"members.review_kyc"},
    ("GET", "/members/{member_id}"): {"members.view"},
    ("GET", "/members/{member_id}/kyc"): {"members.view"},
    ("PATCH", "/members/{member_id}"): {"members.edit"},
    ("POST", "/members/{member_id}/identity-changes"): {"members.identity_request"},
    ("POST", "/members/{member_id}/enable-portal-access"): {"members.portal_access"},
    ("POST", "/members/{member_id}/status-change"): {"members.status_request"},
    ("GET", "/organization/kyc"): {"settings.view"},
    ("PUT", "/organization/kyc"): {"settings.organization"},
    ("POST", "/reversals"): {"reversals.request"},
    ("POST", "/shares/products"): {"shares.manage_products"},
    ("GET", "/shares/products"): {"shares.view"},
    ("GET", "/shares/products/{product_id}"): {"shares.view"},
    ("POST", "/shares/accounts"): {"shares.open_account"},
    ("GET", "/shares/accounts"): {"shares.view"},
    ("GET", "/shares/accounts/{account_id}"): {"shares.view"},
    ("GET", "/shares/accounts/{account_id}/transactions"): {"shares.view"},
    ("POST", "/shares/accounts/{account_id}/purchase"): {"shares.purchase"},
    ("POST", "/shares/accounts/{account_id}/redeem"): {"shares.redeem_request"},
    ("POST", "/savings/products"): {"savings.manage_products"},
    ("GET", "/savings/products"): {"savings.view"},
    ("GET", "/savings/products/{product_id}"): {"savings.view"},
    ("POST", "/savings/accounts"): {"savings.open_account"},
    ("GET", "/savings/accounts"): {"savings.view"},
    ("GET", "/savings/accounts/{account_id}"): {"savings.view"},
    ("GET", "/savings/accounts/{account_id}/transactions"): {"savings.view"},
    ("POST", "/savings/accounts/{account_id}/deposit"): {"savings.deposit"},
    ("POST", "/savings/accounts/{account_id}/withdraw"): {"savings.withdraw_request"},
    ("POST", "/credit/products"): {"loans.manage_products"},
    ("GET", "/credit/products"): {"loans.view"},
    ("GET", "/credit/products/{product_id}"): {"loans.view"},
    ("PATCH", "/credit/products/{product_id}"): {"loans.manage_products"},
    ("POST", "/credit/applications"): {"loans.prepare"},
    ("GET", "/credit/applications"): {"loans.view"},
    ("GET", "/credit/applications/{application_id}"): {"loans.view"},
    ("POST", "/credit/applications/{application_id}/withdraw"): {"loans.prepare"},
    ("POST", "/credit/applications/{application_id}/approve"): {"loans.approve"},
    ("POST", "/credit/applications/{application_id}/reject"): {"loans.approve"},
    ("POST", "/credit/applications/{application_id}/cancel"): {"loans.prepare", "loans.approve"},
    ("POST", "/credit/loans/{application_id}/disburse"): {"loans.payout_request"},
    ("GET", "/credit/loans"): {"loans.view"},
    ("GET", "/credit/loans/{loan_id}"): {"loans.view"},
    ("POST", "/credit/loans/{loan_id}/repayments"): {"loans.repay"},
    ("GET", "/credit/loans/{loan_id}/repayments"): {"loans.view"},
    ("GET", "/credit/loans/{loan_id}/schedule"): {"loans.view"},
    ("POST", "/credit/loans/{loan_id}/write-off"): {"loans.write_off_request"},
    ("POST", "/credit/loans/{loan_id}/recover"): {"loans.repay"},
    ("GET", "/credit/query/loans-eligible-for-fee"): {"loans.view"},
    ("POST", "/credit/applications/{application_id}/guarantors"): {"loans.prepare"},
    ("GET", "/credit/applications/{application_id}/guarantors"): {"loans.view"},
    ("GET", "/credit/applications/{application_id}/guarantor-check"): {"loans.view"},
    ("POST", "/credit/guarantors/{guarantor_id}/accept"): {"loans.prepare"},
    ("POST", "/credit/guarantors/{guarantor_id}/decline"): {"loans.prepare"},
    ("POST", "/credit/loans/{loan_id}/restructure"): {"loans.restructure_request"},
    ("GET", "/credit/loans/{loan_id}/restructurings"): {"loans.view"},
    ("POST", "/credit/payroll-batches"): {"loans.payroll_request"},
    ("POST", "/credit/payroll-batches/csv"): {"loans.payroll_request"},
    ("GET", "/credit/payroll-batches/{batch_id}"): {"loans.view"},
    ("POST", "/credit/payroll-batches/{batch_id}/reject"): {"loans.payroll_approve"},
    ("GET", "/credit/loans/{loan_id}/statement"): {"loans.view"},
    ("GET", "/credit/loans/{loan_id}/statement.pdf"): {"loans.view"},
    ("GET", "/fees/types"): {"fees.view"},
    ("GET", "/fees/types/{fee_type_id}"): {"fees.view"},
    ("POST", "/fees/types"): {"fees.manage_types"},
    ("PATCH", "/fees/types/{fee_type_id}"): {"fees.manage_types"},
    ("GET", "/fees/types/{fee_type_id}/charging-preview"): {"fees.manage_types"},
    ("POST", "/fees/types/{fee_type_id}/confirm-charging"): {"fees.manage_types"},
    ("GET", "/fees/assessments"): {"fees.view"},
    ("GET", "/fees/assessments/{assessment_id}"): {"fees.view"},
    ("POST", "/fees/assessments"): {"fees.charge"},
    ("POST", "/fees/assessments/{assessment_id}/waive"): {"fees.waive_request"},
    ("POST", "/fees/collections"): {"fees.collect"},
    ("GET", "/reporting/trial-balance"): {"reports.financial"},
    ("GET", "/reporting/loan-portfolio"): {"reports.loans"},
    ("GET", "/reporting/income-statement"): {"reports.financial"},
    ("GET", "/reporting/savings-statement"): {"reports.savings"},
    ("GET", "/reporting/fee-collection"): {"reports.savings"},
    ("GET", "/reporting/runs"): {"reports.financial", "reports.loans", "reports.savings"},
    ("POST", "/exports/members/{member_id}"): {"reports.export_member"},
    ("GET", "/exports"): {"reports.export_member"},
    ("GET", "/exports/{export_id}"): {"reports.export_member"},
    ("GET", "/exports/{export_id}/download"): {"reports.export_member"},
    ("DELETE", "/exports/{export_id}"): {"reports.export_member"},
    ("GET", "/dashboard/stats"): {"reports.dashboard"},
    ("GET", "/notifications/me"): ANY_STAFF,
    ("POST", "/notifications/me/{event_id}/read"): ANY_STAFF,
    ("GET", "/notifications/me/preferences"): ANY_STAFF,
    ("PUT", "/notifications/me/preferences"): ANY_STAFF,
    ("GET", "/staff"): {"staff.manage"},
    ("POST", "/staff"): {"staff.manage"},
    ("GET", "/staff/{user_id}"): {"staff.manage"},
    ("PATCH", "/staff/{user_id}"): {"staff.manage"},
    ("PUT", "/staff/{user_id}/roles"): {"staff.manage_roles"},
    ("POST", "/staff/{user_id}/password-reset"): {"staff.manage"},
    ("GET", "/staff-roles"): {"staff.manage"},
    ("GET", "/staff-roles/permissions"): {"staff.manage"},
    ("POST", "/staff-roles"): {"staff.manage_roles"},
    ("GET", "/staff-roles/{role_id}"): {"staff.manage"},
    ("PATCH", "/staff-roles/{role_id}"): {"staff.manage_roles"},
    ("DELETE", "/staff-roles/{role_id}"): {"staff.manage_roles"},
    ("GET", "/billing/me/invoices/{invoice_id}.pdf"): {"settings.billing"},
    ("GET", "/billing/me/subscription"): {"settings.billing"},
    ("GET", "/billing/me/invoices"): {"settings.billing"},
    ("GET", "/billing/me/invoices/{invoice_id}"): {"settings.billing"},
    ("GET", "/support-access"): {"settings.support_access"},
    ("POST", "/support-access/requests/{request_id}/approve"): {"settings.support_access"},
    ("POST", "/support-access/requests/{request_id}/reject"): {"settings.support_access"},
    ("POST", "/support-access/sessions/{impersonation_id}/end"): {"settings.support_access"},
    ("GET", "/audit-log"): {"audit.view", "audit.own_area"},
    ("GET", "/search"): ANY_STAFF,
}

# Staff routes that work before or without a role check: signing in and out.
SIGN_IN = {
    "/auth/token", "/auth/refresh", "/auth/logout", "/auth/me",
    "/auth/password-reset/request", "/auth/password-reset/confirm",
}


def _calls(dependant: object) -> Iterator[object]:
    for d in dependant.dependencies:  # type: ignore[attr-defined]
        yield d.call
        yield from _calls(d)


def _staff_routes() -> dict[tuple[str, str], set[str]]:
    out: dict[tuple[str, str], set[str]] = {}
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        calls = list(_calls(route.dependant))
        if get_current_tenant_user not in calls:
            continue
        gates = [c for c in calls if isinstance(c, RequiresPermission)]
        assert len(gates) <= 1, route.path
        for method in (route.methods or set()) - {"HEAD", "OPTIONS"}:
            out[(method, route.path)] = set(gates[0].permissions) if gates else ANY_STAFF
    return out


def test_every_staff_route_names_its_permission() -> None:
    actual = _staff_routes()
    assert set(actual) == set(ROUTES)
    assert {r: p for r, p in actual.items() if p != ROUTES[r]} == {}


def test_no_other_sacco_route_skips_the_staff_check() -> None:
    """A route with no sign-in at all would not show up above."""
    prefixes = {path.split("/")[1] for _, path in ROUTES} | {"auth"}
    known = {path for _, path in ROUTES} | SIGN_IN
    unchecked = {
        r.path
        for r in app.routes
        if isinstance(r, APIRoute) and r.path.split("/")[1] in prefixes and r.path not in known
    }
    assert unchecked == set()


def test_every_permission_is_used() -> None:
    used = set().union(*ROUTES.values()) | set(operation_type_permissions.values())
    assert set(ALL) - used == set()


def test_catalogue_is_consistent() -> None:
    assert len(BY_KEY) == len(CATALOGUE)
    for p in CATALOGUE:
        assert p.area in AREAS
        assert set(p.needs) <= ALL - ADMIN_ONLY


def test_the_portal_knows_the_same_permissions() -> None:
    source = Path("admin/packages/schemas/src/staff-roles.ts").read_text()
    block = source.split("STAFF_PERMISSIONS = [")[1].split("]")[0]
    assert re.findall(r'"([^"]+)"', block) == [p.key for p in CATALOGUE]


def test_starting_roles_are_usable_and_follow_the_duties() -> None:
    roles = {r.name: r.permissions for r in STARTING_ROLES}
    assert set(roles) == {"Manager", "Loan officer", "Cashier"}
    for permissions in roles.values():
        assert with_needed(permissions) == permissions
        assert not permissions & ADMIN_ONLY
    # Nobody who prepares or enters something may approve it.
    assert not roles["Loan officer"] & APPROVALS
    assert not roles["Cashier"] & APPROVALS
    assert roles["Manager"] & APPROVALS == APPROVALS - {"ledger.journal_approve"}
    # The admin approves but does no daily entry; with the three roles, everything.
    assert ADMIN_PERMISSIONS >= APPROVALS
    assert not {"savings.deposit", "members.register", "loans.prepare"} & ADMIN_PERMISSIONS
    assert ADMIN_PERMISSIONS.union(*roles.values()) == ALL
    # What account managers lose without the extra "Journal approver" role (027).
    admin_only_before = {
        "savings.manage_products", "shares.manage_products", "loans.manage_products",
        "fees.manage_types", "ledger.manage_accounts", "staff.manage", "staff.manage_roles",
        "settings.organization", *ADMIN_ONLY,
    }
    assert ALL - admin_only_before - frozenset().union(*roles.values()) == {
        "ledger.journal_approve"
    }


def test_every_sacco_operation_names_who_requests_and_approves_it() -> None:
    sacco = {
        op for op in approval_registry
        if op.split(".")[0] in {
            "credit", "fees", "ledger", "members", "savings", "shares", "transactions"
        }
    }
    assert len(sacco) == 12
    for op in sacco:
        assert BY_KEY[operation_type_permissions[op]].kind == "approve"
        assert BY_KEY[request_permissions[op]].kind == "work"
    approve = [operation_type_permissions[op] for op in sacco]
    assert set(approve) == APPROVALS  # one each, so they can be given separately
    assert len(approve) == len(set(approve))
    # These move no money.
    assert sacco - set(approval_terms_registry) == {
        "members.change_status", "members.change_identity"
    }
