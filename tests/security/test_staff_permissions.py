"""What staff can really do over HTTP, given their roles."""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.audit.models import TenantAuditLog
from app.modules.credit.models import LoanProduct
from app.modules.iam.permissions import ADMIN_PERMISSIONS, ALL, STARTING_ROLES
from app.platform_.provisioning.migrations import run_tenant_migrations
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    _seed_member,
    _seed_member_data,
    _seed_products,
    _seed_tenant_user,
    _tenant_session,
    operator_headers,
    tenant_db_override,
)
from tests.security.staff_roles import Sacco, sacco
from tests.security.test_sacco_roles import ANY_STAFF, ROUTES

pytestmark = pytest.mark.real_permissions


@pytest.fixture
def engine(test_engine: AsyncEngine) -> AsyncEngine:
    return test_engine


async def _allowed(x: Sacco, who: uuid.UUID) -> set[tuple[str, str]]:
    """Every staff route that doesn't refuse ``who``. Permission is judged before the
    body, so an empty request to a made-up record is enough to tell."""
    out = set()
    for method, path in ROUTES:
        url = re.sub(r"\{\w+\}", str(uuid.uuid4()), path)
        r = await x.call(who, method, url, {} if method != "GET" else None)
        assert r.status_code < 500, f"{method} {path}: {r.text}"
        if r.status_code != 403:
            out.add((method, path))
        else:
            assert r.json()["code"] == "permission_denied", f"{method} {path}: {r.text}"
    return out


def _expected(held: frozenset[str]) -> set[tuple[str, str]]:
    return {r for r, any_of in ROUTES.items() if any_of is ANY_STAFF or any_of & held}


@pytest.mark.parametrize("role", STARTING_ROLES, ids=lambda r: r.name)
async def test_each_starting_role_reaches_exactly_its_routes(
    engine: AsyncEngine, role: object
) -> None:
    async with sacco(engine) as x:
        person = await x.staff(role.name)  # type: ignore[attr-defined]
        assert await _allowed(x, person) == _expected(role.permissions)  # type: ignore[attr-defined]


async def test_admin_combined_custom_and_no_role_reach_exactly_their_routes(
    engine: AsyncEngine,
) -> None:
    async with sacco(engine) as x:
        assert await _allowed(x, await x.staff(is_admin=True)) == _expected(ADMIN_PERMISSIONS)
        everything = await x.staff("Manager", "Loan officer", "Cashier", is_admin=True)
        assert await _allowed(x, everything) == set(ROUTES)
        two = await x.staff("Loan officer", "Cashier")
        by_name = {r.name: r.permissions for r in STARTING_ROLES}
        assert await _allowed(x, two) == _expected(by_name["Loan officer"] | by_name["Cashier"])
        await x.role("Auditor", {"audit.view", "ledger.view"})
        assert await _allowed(x, await x.staff("Auditor")) == _expected(
            frozenset({"audit.view", "ledger.view"})
        )
        assert await _allowed(x, await x.staff()) == _expected(frozenset())


async def test_a_role_change_counts_on_the_next_request(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff(is_admin=True)
        cashier = await x.staff("Cashier")
        assert (await x.call(cashier, "GET", "/savings/accounts")).status_code == 200
        r = await x.call(admin, "PUT", f"/staff/{cashier}/roles", {"role_ids": []})
        assert r.json()["roles"] == []
        r = await x.call(cashier, "GET", "/savings/accounts")
        assert r.status_code == 403
        assert r.json() == {
            "code": "permission_denied",
            "detail": "Your roles don't allow this: See savings products and accounts. "
            "Ask your SACCO admin if you need it.",
        }


async def test_admin_only_and_unknown_permissions_in_a_role_count_for_nothing(
    engine: AsyncEngine,
) -> None:
    """Even if such a row got into the database."""
    async with sacco(engine) as x:
        await x.role("Forged", {"settings.support_access", "settings.approval_rules", "x.y"})
        assert await _allowed(x, await x.staff("Forged")) == _expected(frozenset())


# ── Managing roles ───────────────────────────────────────────────────────────


async def test_admin_creates_copies_renames_and_deletes_a_role(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff(is_admin=True)
        r = await x.call(
            admin, "POST", "/staff-roles",
            {"name": "  Senior cashier ", "permissions": ["savings.withdraw_approve"]},
        )
        assert r.status_code == 201, r.text
        role = r.json()
        # What approving a withdrawal needs is added.
        assert role["name"] == "Senior cashier"
        assert role["permissions"] == ["members.view", "savings.view", "savings.withdraw_approve"]
        url = f"/staff-roles/{role['id']}"

        for name in ("senior CASHIER", "Cashier"):
            taken = await x.call(admin, "POST", "/staff-roles", {"name": name, "permissions": []})
            assert taken.status_code == 409, taken.text
        assert (await x.call(admin, "PATCH", url, {"name": "cashier"})).status_code == 409
        for bad in (["nope.nope"], ["settings.support_access"]):
            r = await x.call(admin, "PATCH", url, {"permissions": bad})
            assert r.status_code == 422, r.text

        r = await x.call(admin, "PATCH", url, {"name": "Head cashier"})
        assert (r.json()["name"], r.json()["permissions"]) == ("Head cashier", role["permissions"])

        x.roles["Head cashier"] = uuid.UUID(role["id"])
        holder = await x.staff("Head cashier")
        r = await x.call(admin, "DELETE", url)
        assert r.status_code == 409
        assert r.json()["detail"] == "1 person holds this role. Give them another role first."
        await x.call(
            admin, "PUT", f"/staff/{holder}/roles", {"role_ids": [str(x.roles["Cashier"])]}
        )
        assert (await x.call(admin, "DELETE", url)).status_code == 204
        assert (await x.call(admin, "GET", url)).status_code == 404

        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            rows = (
                await s.scalars(
                    select(TenantAuditLog)
                    .where(TenantAuditLog.record_id.in_([uuid.UUID(role["id"]), holder]))
                    .where(TenantAuditLog.table_name.in_(["staff_roles", "staff_user_roles"]))
                    .order_by(TenantAuditLog.occurred_at)
                )
            ).all()
            assert [(r.table_name, r.operation) for r in rows] == [
                ("staff_roles", "insert"), ("staff_roles", "update"),
                ("staff_user_roles", "update"), ("staff_roles", "delete"),
            ]
            assert {r.actor_id for r in rows} == {admin}
            assert rows[1].before_state["name"] == "Senior cashier"
            assert rows[1].after_state["name"] == "Head cashier"
            assert rows[2].before_state["roles"] == ["Head cashier"]
            assert rows[2].after_state["roles"] == ["Cashier"]


async def _role_manager(x: Sacco) -> uuid.UUID:
    """Not an admin, but trusted with roles and with what a cashier does."""
    if "HR" not in x.roles:
        await x.role("HR", {"staff.manage", "staff.manage_roles"})
    return await x.staff("HR", "Cashier")


async def test_a_role_manager_deals_only_in_what_they_hold(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        hr = await _role_manager(x)
        other = await x.staff("Manager")
        new = await x.staff()
        cashier, manager = str(x.roles["Cashier"]), str(x.roles["Manager"])

        ok = await x.call(hr, "PUT", f"/staff/{new}/roles", {"role_ids": [cashier]})
        assert ok.status_code == 200, ok.text
        attempts = [
            ("PUT", f"/staff/{new}/roles", {"role_ids": [cashier, manager]}),
            # Taking away what outranks them is refused too.
            ("PUT", f"/staff/{other}/roles", {"role_ids": []}),
            ("POST", "/staff-roles", {"name": "Boss", "permissions": ["loans.approve"]}),
            ("PATCH", f"/staff-roles/{cashier}", {"permissions": ["loans.approve"]}),
            ("PATCH", f"/staff-roles/{manager}", {"permissions": []}),
            ("PATCH", f"/staff-roles/{manager}", {"name": "Nobody"}),
            ("DELETE", f"/staff-roles/{x.roles['Loan officer']}", None),
            ("POST", "/staff", {"email": "p1@test.example", "full_name": "P",
                                "role_ids": [manager]}),
        ]
        before = {name: await x.permissions_in(name) for name in x.roles}
        for method, path, body in attempts:
            r = await x.call(hr, method, path, body)
            assert r.status_code == 403, f"{method} {path} {body}: {r.status_code} {r.text}"
            assert "You can only give out what you can do yourself" in r.json()["detail"]
        assert {name: await x.permissions_in(name) for name in x.roles} == before
        # The refused new person was not left behind without roles.
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            assert not await s.scalar(
                text("SELECT count(*) FROM tenant_users WHERE email = 'p1@test.example'")
            )


async def test_only_an_admin_deals_with_admins(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff(is_admin=True)
        hr = await _role_manager(x)
        person = await x.staff()
        for method, path, body in (
            ("POST", "/staff", {"email": "p2@test.example", "full_name": "P", "is_admin": True}),
            ("PATCH", f"/staff/{person}", {"is_admin": True}),
            ("PATCH", f"/staff/{hr}", {"is_admin": True}),
            ("PATCH", f"/staff/{admin}", {"is_active": False}),
            ("PATCH", f"/staff/{admin}", {"full_name": "Renamed"}),
            ("PUT", f"/staff/{admin}/roles", {"role_ids": []}),
            ("POST", f"/staff/{admin}/password-reset", None),
        ):
            r = await x.call(hr, method, path, body)
            assert r.status_code == 403, f"{method} {path}: {r.status_code} {r.text}"
        r = await x.call(admin, "PATCH", f"/staff/{person}", {"is_admin": True})
        assert r.json()["is_admin"] is True


async def test_nobody_changes_their_own_roles(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff(is_admin=True)
        await x.staff(is_admin=True)  # so the last-admin rule isn't what refuses
        hr = await _role_manager(x)
        for who in (admin, hr):
            r = await x.call(
                who, "PUT", f"/staff/{who}/roles", {"role_ids": [str(x.roles["Cashier"])]}
            )
            assert r.status_code == 403
            assert "your own roles" in r.json()["detail"]
        r = await x.call(admin, "PATCH", f"/staff/{admin}", {"is_admin": False})
        assert r.status_code == 403, r.text

        # Nor by adding to a role they hold.
        holder = await x.staff("Cashier", is_admin=True)
        url = f"/staff-roles/{x.roles['Cashier']}"
        r = await x.call(holder, "PATCH", url, {"permissions": ["loans.prepare"]})
        assert r.status_code == 403
        assert "add to your own permissions" in r.json()["detail"]
        # Narrowing it, or adding what they already have, is fine.
        r = await x.call(holder, "PATCH", url, {"permissions": ["savings.deposit", "audit.view"]})
        assert r.status_code == 200, r.text


async def test_roles_of_another_sacco_are_out_of_reach(engine: AsyncEngine) -> None:
    schema = f"tenant_r{uuid.uuid4().hex[:8]}"
    async with engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        async with sacco(engine) as x:
            here = await x.staff("Cashier", is_admin=True)
            there = await _seed_other(engine, schema)
            async with tenant_db_override(engine, schema):
                headers = operator_headers(there)
                roles = {r["name"]: r for r in
                         (await x.c.get("/staff-roles", headers=headers)).json()}
                assert set(roles) == {"Manager", "Loan officer", "Cashier"}
                assert {r["holders"] for r in roles.values()} == {0}
                r = await x.c.get(f"/staff-roles/{x.roles['Cashier']}", headers=headers)
                assert r.status_code == 404
                r = await x.c.put(
                    f"/staff/{await _seed_other(engine, schema)}/roles",
                    json={"role_ids": [str(x.roles["Cashier"])]}, headers=headers,
                )
                assert r.status_code == 422, r.text
                assert (await x.c.get(f"/staff/{here}", headers=headers)).status_code == 404
            other_role = roles["Cashier"]["id"]
            assert (await x.call(here, "GET", f"/staff-roles/{other_role}")).status_code == 404
            assert (await x.call(here, "DELETE", f"/staff-roles/{other_role}")).status_code == 404
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


async def _seed_other(engine: AsyncEngine, schema: str) -> uuid.UUID:
    from tests.security.conftest import Seeded

    return await _seed_tenant_user(engine, schema, seeded=Seeded())  # goes with the schema


# ── Approvals ────────────────────────────────────────────────────────────────


async def _journal(x: Sacco, who: uuid.UUID, amount: str) -> str:
    """A manual ledger entry waiting for approval. Returns the request id."""
    products = await _seed_products(x.engine, TEST_TENANT_SCHEMA, seeded=x.seeded)
    other = await _seed_products(x.engine, TEST_TENANT_SCHEMA, seeded=x.seeded)
    r = await x.call(
        who, "POST", "/ledger/journal-entries/submit",
        {
            "description": "roles test",
            "idempotency_key": uuid.uuid4().hex,
            "lines": [
                {"account_id": str(products.gl_id), "debit_amount": amount, "credit_amount": "0"},
                {"account_id": str(other.gl_id), "debit_amount": "0", "credit_amount": amount},
            ],
        },
    )
    assert r.status_code in (201, 202), r.text
    requests = (await x.call(who, "GET", "/approvals?status=pending")).json()
    return str(requests[0]["id"])


async def _status_change(x: Sacco, who: uuid.UUID) -> str:
    member = await _seed_member(
        x.engine, TEST_TENANT_SCHEMA, email=f"{uuid.uuid4().hex[:8]}@test.example", seeded=x.seeded
    )
    r = await x.call(
        who, "POST", f"/members/{member}/status-change",
        {"new_status": "suspended", "idempotency_key": uuid.uuid4().hex},
    )
    assert r.status_code in (201, 202), r.text
    requests = (await x.call(who, "GET", "/approvals?status=pending")).json()
    return str(requests[0]["id"])


async def test_each_kind_of_request_has_its_own_approvers(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        officer = await x.staff("Loan officer")
        cashier = await x.staff("Cashier")
        manager = await x.staff("Manager")
        await x.role("Loans only", {"loans.approve"})
        loans_only = await x.staff("Loans only")
        request = await _status_change(x, officer)

        for action in ("approve", "reject"):
            for who in (cashier, loans_only):
                r = await x.call(who, "POST", f"/approvals/{request}/{action}", {})
                assert r.status_code == 403, r.text
        # People who can neither make nor decide it don't see it.
        for who, seen, decide in (
            (officer, True, False), (manager, True, True),
            (cashier, False, None), (loans_only, False, None),
        ):
            listed = {a["id"]: a for a in (await x.call(who, "GET", "/approvals")).json()}
            assert (request in listed) is seen
            one = await x.call(who, "GET", f"/approvals/{request}")
            assert one.status_code == (200 if seen else 404)
            if seen:
                assert listed[request]["can_decide"] is decide
                assert one.json()["can_decide"] is decide

        # Only people who can approve it are told.
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            told = set(await s.scalars(text(
                "SELECT recipient_user_id FROM notification_events "
                "WHERE event_code = 'maker_checker_pending'"
            )))
        assert manager in told
        assert not told & {officer, cashier, loans_only}

        r = await x.call(manager, "POST", f"/approvals/{request}/approve", {})
        assert r.json()["status"] == "executed", r.text


async def test_nobody_approves_their_own_request_whatever_they_hold(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        both = await x.staff("Manager", "Loan officer", "Cashier", is_admin=True)
        request = await _status_change(x, both)
        for action in ("approve", "reject"):
            r = await x.call(both, "POST", f"/approvals/{request}/{action}", {})
            assert r.status_code == 400
            assert "forbidden" in r.json()["detail"]
        r = await x.call(both, "GET", f"/approvals/{request}")
        assert (r.json()["status"], r.json()["can_decide"]) == ("pending", False)


async def test_permission_lost_after_the_request_was_made(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff(is_admin=True)
        manager = await x.staff("Manager")
        request = await _status_change(x, await x.staff("Loan officer"))
        assert (await x.call(manager, "GET", f"/approvals/{request}")).json()["can_decide"]
        # Still an approver of other things, so the general page lets them in.
        left = sorted(await x.permissions_in("Manager") - {"members.status_approve"})
        r = await x.call(
            admin, "PATCH", f"/staff-roles/{x.roles['Manager']}", {"permissions": left}
        )
        assert r.status_code == 200, r.text
        r = await x.call(manager, "POST", f"/approvals/{request}/approve", {})
        assert r.status_code == 403
        assert "Approve member status changes" in r.json()["detail"]


async def test_two_approvers_above_the_amount(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        manager = await x.staff("Manager")
        first, second = await x.staff(is_admin=True), await x.staff(is_admin=True)

        async def required(request: str) -> int:
            r = await x.call(first, "GET", f"/approvals/{request}")
            return int(r.json()["required_approvals"])

        r = await x.call(first, "GET", "/approvals/settings")
        assert r.json() == {"two_approver_amount": None}
        assert await required(await _journal(x, manager, "9000")) == 1  # off

        r = await x.call(manager, "PUT", "/approvals/settings", {"two_approver_amount": None})
        assert r.status_code == 403
        r = await x.call(first, "PUT", "/approvals/settings", {"two_approver_amount": "500"})
        assert r.status_code == 200, r.text
        assert await required(await _journal(x, manager, "500")) == 1  # not above it
        big = await _journal(x, manager, "500.01")
        assert await required(big) == 2

        # Fixed when made: switching the rule off changes nothing for this one.
        await x.call(first, "PUT", "/approvals/settings", {"two_approver_amount": None})
        r = await x.call(first, "POST", f"/approvals/{big}/approve", {})
        assert r.json()["status"] == "pending", r.text
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            changes = (await s.scalars(
                select(TenantAuditLog).where(
                    TenantAuditLog.table_name == "approval_settings",
                    TenantAuditLog.actor_id == first,
                ).order_by(TenantAuditLog.occurred_at)
            )).all()
        assert [c.after_state["two_approver_amount"] for c in changes] == ["500", None]

        r = await x.call(second, "POST", f"/approvals/{big}/approve", {})
        assert r.json()["status"] == "executed", r.text


async def test_the_same_person_does_not_count_twice(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        manager, admin = await x.staff("Manager"), await x.staff(is_admin=True)
        await x.call(admin, "PUT", "/approvals/settings", {"two_approver_amount": "1"})
        request = await _journal(x, manager, "100")
        assert (await x.call(admin, "POST", f"/approvals/{request}/approve", {})).is_success
        for action in ("approve", "reject"):
            r = await x.call(admin, "POST", f"/approvals/{request}/{action}", {})
            assert r.status_code == 400, r.text
            assert "already approved" in r.json()["detail"]
        r = (await x.call(admin, "GET", f"/approvals/{request}")).json()
        assert (r["status"], r["current_approvals"], r["can_decide"]) == ("pending", 1, False)


async def test_two_approvals_at_the_same_moment_are_both_counted(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        manager = await x.staff("Manager")
        admins = [await x.staff(is_admin=True) for _ in range(2)]
        await x.call(admins[0], "PUT", "/approvals/settings", {"two_approver_amount": "1"})
        for _ in range(5):
            request = await _journal(x, manager, "100")
            await asyncio.gather(
                *(x.call(a, "POST", f"/approvals/{request}/approve", {}) for a in admins)
            )
            r = await x.call(admins[0], "GET", f"/approvals/{request}")
            assert (r.json()["status"], r.json()["current_approvals"]) == ("executed", 2)


async def test_a_hand_made_request_cannot_ask_for_fewer_approvers(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        admin = await x.staff("Manager", "Loan officer", "Cashier", is_admin=True)
        products = await _seed_products(engine, TEST_TENANT_SCHEMA, seeded=x.seeded)
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            product = await s.get_one(LoanProduct, products.loan_product_id)
            product.required_approvals = 3
            product.write_off_threshold = Decimal("100")
        member = await _seed_member(
            engine, TEST_TENANT_SCHEMA, email="terms@test.example", seeded=x.seeded
        )
        data = await _seed_member_data(
            engine, TEST_TENANT_SCHEMA, member, products, seeded=x.seeded
        )
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            application = await s.scalar(
                text("SELECT loan_application_id FROM loans WHERE id = :i"), {"i": data.loan_id}
            )
        for operation, payload, needed in (
            ("credit.approve_application",
             {"application_id": str(application), "approved_amount": "10"}, 3),
            ("credit.write_off", {"loan_id": str(data.loan_id), "amount": "100"}, 1),
            ("credit.write_off", {"loan_id": str(data.loan_id), "amount": "101"}, 2),
            ("credit.restructure_schedule", {"loan_id": str(data.loan_id)}, 2),
        ):
            r = await x.call(
                admin, "POST", "/approvals",
                {"operation_type": operation, "payload": payload, "required_approvals": 1},
            )
            assert r.status_code == 201, r.text
            assert r.json()["required_approvals"] == needed, operation
        for broken in ({}, {"loan_id": str(data.loan_id), "amount": "NaN"}):
            await x.call(admin, "PUT", "/approvals/settings", {"two_approver_amount": "1"})
            r = await x.call(
                admin, "POST", "/approvals",
                {"operation_type": "credit.write_off", "payload": broken},
            )
            assert r.status_code == 400, r.text

        # An admin without a working role can't get round their own forms with it.
        plain = await x.staff(is_admin=True)
        r = await x.call(
            plain, "POST", "/approvals",
            {"operation_type": "savings.withdraw", "payload": {"amount": "1"}},
        )
        assert r.status_code == 403, r.text


async def test_a_loan_officers_small_write_off_waits_for_approval(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        products = await _seed_products(engine, TEST_TENANT_SCHEMA, seeded=x.seeded)
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            product = await s.get_one(LoanProduct, products.loan_product_id)
            product.write_off_threshold = Decimal("1000")
            code = await s.scalar(
                text("SELECT code FROM chart_of_accounts WHERE id = :i"), {"i": products.gl_id}
            )
            await s.execute(
                text("UPDATE chart_of_accounts SET account_type = 'expense' WHERE id = :i"),
                {"i": products.gl_id},
            )
        member = await _seed_member(
            engine, TEST_TENANT_SCHEMA, email="small@test.example", seeded=x.seeded
        )
        data = await _seed_member_data(
            engine, TEST_TENANT_SCHEMA, member, products, seeded=x.seeded
        )
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            await s.execute(
                text("UPDATE loans SET outstanding_principal = 5000 WHERE id = :i"),
                {"i": data.loan_id},
            )
        officer = await x.staff("Loan officer")
        r = await x.call(
            officer, "POST", f"/credit/loans/{data.loan_id}/write-off",
            {"amount": "50", "reason": "small balance", "idempotency_key": uuid.uuid4().hex,
             "loan_loss_account_code": code},
        )
        assert r.status_code == 201, r.text
        assert r.json()["direct"] is False
        request = await x.call(officer, "GET", f"/approvals/{r.json()['approval_request_id']}")
        assert request.json()["required_approvals"] == 1


# ── What a role lets someone read ────────────────────────────────────────────


async def test_audit_log_is_limited_to_the_persons_own_areas(engine: AsyncEngine) -> None:
    async with sacco(engine) as x:
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            marker = uuid.uuid4()
            for table in ("members", "loans", "savings_accounts", "staff_roles", "fee_types"):
                s.add(TenantAuditLog(
                    table_name=table, record_id=marker, operation="update", actor_type="system",
                    before_state={}, after_state={},
                    occurred_at=datetime.now(UTC),
                ))

        async def tables(*roles: str, is_admin: bool = False) -> set[str]:
            who = await x.staff(*roles, is_admin=is_admin)
            r = await x.call(who, "GET", f"/audit-log?record_id={marker}")
            assert r.json()["total"] == len(r.json()["items"])
            return {i["table_name"] for i in r.json()["items"]}

        everything = {"members", "loans", "savings_accounts", "staff_roles", "fee_types"}
        assert await tables("Loan officer") == {"members", "loans", "savings_accounts"}
        assert await tables("Cashier") == {"savings_accounts", "loans", "fee_types"}
        assert await tables("Manager") == everything
        assert await tables(is_admin=True) == everything
        cashier = await x.staff("Cashier")
        r = await x.call(cashier, "GET", f"/audit-log?record_id={marker}&table_name=staff_roles")
        assert r.json()["total"] == 0


async def test_support_access_accounts_see_everything_and_change_nothing(
    engine: AsyncEngine,
) -> None:
    from app.modules.iam.roles.access import permissions_of, staff_who_can
    from app.modules.iam.tenant_users.models import TenantUser

    async with sacco(engine) as x:
        shadow_id = await _seed_tenant_user(
            engine, TEST_TENANT_SCHEMA, seeded=x.seeded, impersonation_id=uuid.uuid4()
        )
        async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
            shadow = await s.get_one(TenantUser, shadow_id)
            assert {p for p in ALL if p.endswith(".view")} <= await permissions_of(s, shadow)
            # require_live_view_only_access refuses their writes; nobody asks them to approve.
            assert shadow_id not in {u.id for u in await staff_who_can(s, "loans.approve")}
        r = await x.call(await x.staff(is_admin=True), "GET", f"/staff/{shadow_id}")
        assert r.status_code == 404
