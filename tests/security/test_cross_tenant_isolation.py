"""Phase 9 isolation suite — member self-service cross-member access.

Every /member/* read is scoped to the authenticated member, and every
id-addressed /member/* route returns 404 (never 403, never data) for another
member's record. Both members always have data on every surface, so a
"scoped" assertion can never pass vacuously on an empty list, and each 404 is
paired with a positive control proving the same route serves the owner.

A failure here is a REAL isolation bug: report it, never loosen the test.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.ledger.models import JournalEntry
from app.modules.members.models import Member
from app.platform_.provisioning.migrations import run_tenant_migrations
from tests.modules.reversals.scene import Books, books  # noqa: F401
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    MemberData,
    Seeded,
    _client,
    _ensure_test_tenant,
    _seed_member,
    _seed_member_data,
    _seed_platform_user,
    _seed_products,
    _seed_tenant,
    _seed_tenant_user,
    _tenant_session,
    member_headers,
    operator_headers,
    platform_db_override,
    platform_headers,
    tenant_db_override,
)
from tests.security.staff_roles import sacco


@asynccontextmanager
async def _two_members(
    engine: AsyncEngine,
) -> AsyncIterator[tuple[AsyncClient, MemberData, MemberData]]:
    """Seed members A and B (each with a row on every surface) + a client."""
    seeded = Seeded()
    try:
        products = await _seed_products(engine, TEST_TENANT_SCHEMA, seeded=seeded)
        data = []
        for label in ("a", "b"):
            mid = await _seed_member(
                engine,
                TEST_TENANT_SCHEMA,
                email=f"iso-{label}-{uuid.uuid4().hex[:6]}@example.com",
                seeded=seeded,
            )
            data.append(
                await _seed_member_data(
                    engine, TEST_TENANT_SCHEMA, mid, products, seeded=seeded
                )
            )
        async with tenant_db_override(engine, TEST_TENANT_SCHEMA), _client() as c:
            yield c, data[0], data[1]
    finally:
        await seeded.cleanup(engine)


# ── List endpoints: scoped to the caller ──────────────────────────────────────

_LIST_SURFACES = [
    ("/member/savings", "savings_account_id"),
    ("/member/shares", "share_account_id"),
    ("/member/loans", "loan_id"),
    ("/member/fees", "fee_assessment_id"),
    ("/member/exports", "export_id"),
]


@pytest.mark.parametrize(("path", "attr"), _LIST_SURFACES)
async def test_member_list_is_scoped_to_caller(
    test_engine: AsyncEngine, path: str, attr: str
) -> None:
    async with _two_members(test_engine) as (c, a, b):
        r = await c.get(path, headers=member_headers(a.member_id))
        assert r.status_code == 200, r.text
        ids = {row["id"] for row in r.json()}
        assert str(getattr(a, attr)) in ids, "positive control: own row must be listed"
        assert str(getattr(b, attr)) not in ids, f"{path} leaked another member's row"
        for row in r.json():
            if "member_id" in row:
                assert row["member_id"] == str(a.member_id)


async def test_a_loan_penalty_is_shown_to_its_borrower_only(books: Books) -> None:  # noqa: F811
    ann, bob = await books.member("Ann"), await books.member("Bob")
    await books.run(lambda s: s.execute(text("UPDATE members SET portal_enabled = true")))
    fee = str(await books.penalty(await books.loan(amount="12000", borrower=ann), "500"))
    async with tenant_db_override(books.engine, TEST_TENANT_SCHEMA), _client() as c:
        for member, seen in ((ann, [fee]), (bob, [])):
            r = await c.get("/member/fees", headers=member_headers(member))
            assert [f["id"] for f in r.json()] == seen, r.text


# ── Id-addressed endpoints: another member's id → 404 ─────────────────────────

_ID_ROUTES = [
    ("/member/savings/{id}/transactions", "savings_account_id"),
    ("/member/loans/{id}", "loan_id"),
    ("/member/loans/{id}/schedule", "loan_id"),
    ("/member/loans/{id}/statement", "loan_id"),
    ("/member/exports/{id}", "export_id"),
    ("/member/exports/{id}/download", "export_id"),
]


@pytest.mark.parametrize(("template", "attr"), _ID_ROUTES)
async def test_member_cannot_read_another_members_record(
    test_engine: AsyncEngine, template: str, attr: str
) -> None:
    async with _two_members(test_engine) as (c, a, b):
        own = await c.get(
            template.format(id=getattr(a, attr)), headers=member_headers(a.member_id)
        )
        assert own.status_code == 200, f"positive control failed: {own.text}"

        foreign = await c.get(
            template.format(id=getattr(b, attr)), headers=member_headers(a.member_id)
        )
        assert foreign.status_code == 404, (
            f"{template} returned {foreign.status_code} for another member's record "
            "(must be 404 — never 403, never data)"
        )
        assert str(b.member_id) not in foreign.text


async def test_member_export_download_never_returns_another_members_bytes(
    test_engine: AsyncEngine,
) -> None:
    async with _two_members(test_engine) as (c, a, b):
        own = await c.get(
            f"/member/exports/{a.export_id}/download", headers=member_headers(a.member_id)
        )
        assert own.status_code == 200
        assert own.content == f"secret-for-{a.member_id}".encode()

        foreign = await c.get(
            f"/member/exports/{b.export_id}/download", headers=member_headers(a.member_id)
        )
        assert foreign.status_code == 404
        assert f"secret-for-{b.member_id}".encode() not in foreign.content


async def test_member_cannot_cancel_another_members_export(
    test_engine: AsyncEngine,
) -> None:
    async with _two_members(test_engine) as (c, a, b):
        r = await c.delete(
            f"/member/exports/{b.export_id}", headers=member_headers(a.member_id)
        )
        assert r.status_code == 404
        # B's export is untouched and still downloadable by B.
        still = await c.get(
            f"/member/exports/{b.export_id}/download", headers=member_headers(b.member_id)
        )
        assert still.status_code == 200


async def test_unknown_or_ineligible_member_is_rejected(test_engine: AsyncEngine) -> None:
    async with _two_members(test_engine) as (c, a, _b):
        r = await c.get("/member/savings", headers=member_headers(uuid.uuid4()))
        assert r.status_code == 401
        # A member id is not interchangeable with an operator credential.
        r = await c.get(
            "/member/savings",
            headers={"X-Tenant-Actor-ID": str(a.member_id), "X-Tenant-Slug": "test-tenant"},
        )
        assert r.status_code in (401, 422)


# ══ Part 2 (Task 7): billing, search, notifications, approvals, impersonation ══


# ── Billing: /billing/me/* never serves another tenant's invoice ────────────


async def _seed_subscription_and_invoice(
    engine: AsyncEngine, tenant_id: uuid.UUID, plan_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    from app.platform_.billing.services import InvoiceService, SubscriptionService

    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        s.sync_session.info["is_platform"] = True
        sub = await SubscriptionService(s).assign(tenant_id=tenant_id, plan_id=plan_id)
        sub_id = sub.id
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        s.sync_session.info["is_platform"] = True
        inv = await InvoiceService(s).generate_for_subscription(subscription_id=sub_id)
        return sub_id, inv.id


async def test_billing_me_never_serves_another_tenants_invoice(
    test_engine: AsyncEngine,
) -> None:
    """Re-asserts test_api_me.py::test_get_my_invoice_404_for_other_tenant as
    part of the canonical isolation suite, extended to the list + PDF routes."""
    from decimal import Decimal

    from app.platform_.billing.models import SubscriptionPlan
    from app.platform_.models import Tenant

    seeded = Seeded()
    sub_ids: list[uuid.UUID] = []
    inv_ids: list[uuid.UUID] = []
    tenant_a = await _ensure_test_tenant(test_engine, seeded=seeded)
    async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
        row = await s.get(Tenant, tenant_a.id)
        assert row is not None
        prior = (row.current_subscription_id, row.subscription_status)
    try:
        tenant_b = await _seed_tenant(test_engine, seeded=seeded)
        operator = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            plan = SubscriptionPlan(
                code=f"iso-plan-{uuid.uuid4().hex[:8]}",
                name="Isolation Plan",
                base_price=Decimal("60000.0000"),
                billing_period="monthly",
            )
            s.add(plan)
            await s.flush()
            plan_id = plan.id
        for tid in (tenant_a.id, tenant_b.id):
            sub_id, inv_id = await _seed_subscription_and_invoice(test_engine, tid, plan_id)
            sub_ids.append(sub_id)
            inv_ids.append(inv_id)
        own_inv, foreign_inv = inv_ids

        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            hdr = operator_headers(operator)
            r = await c.get("/billing/me/invoices", headers=hdr)
            assert r.status_code == 200, r.text
            ids = {i["id"] for i in r.json()}
            assert str(own_inv) in ids, "positive control: own invoice must be listed"
            assert str(foreign_inv) not in ids

            for template in ("/billing/me/invoices/{id}", "/billing/me/invoices/{id}.pdf"):
                own = await c.get(template.format(id=own_inv), headers=hdr)
                assert own.status_code == 200, f"positive control {template}: {own.text}"
                foreign = await c.get(template.format(id=foreign_inv), headers=hdr)
                assert foreign.status_code == 404, (
                    f"{template} returned {foreign.status_code} for another tenant's invoice"
                )
    finally:
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            await s.execute(
                text(
                    "UPDATE platform.tenants SET current_subscription_id = :sub,"
                    " subscription_status = :status WHERE id = :id"
                ),
                {"sub": prior[0], "status": prior[1], "id": tenant_a.id},
            )
            if inv_ids:
                await s.execute(
                    text("DELETE FROM platform.invoice_line_items WHERE invoice_id = ANY(:ids)"),
                    {"ids": inv_ids},
                )
                await s.execute(
                    text("DELETE FROM platform.invoices WHERE id = ANY(:ids)"), {"ids": inv_ids}
                )
            if sub_ids:
                await s.execute(
                    text("UPDATE platform.tenants SET current_subscription_id = NULL"
                         " WHERE current_subscription_id = ANY(:ids)"),
                    {"ids": sub_ids},
                )
                await s.execute(
                    text("DELETE FROM platform.subscriptions WHERE id = ANY(:ids)"),
                    {"ids": sub_ids},
                )
            await s.execute(
                text("DELETE FROM platform.subscription_plans WHERE code LIKE 'iso-plan-%'")
            )
        await seeded.cleanup(test_engine)


# ── Search: the tenant filter is server-derived and audience-locked ──────────


class _RecordingES:
    """Stands in for AsyncElasticsearch; records every search call."""

    calls: list[dict[str, Any]]

    def __init__(self) -> None:
        self.calls = []

    async def search(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"hits": {"hits": []}}

    async def close(self) -> None:
        return None


def _tenant_schema_terms(node: Any) -> list[str]:
    """Every `{"term": {"tenant_schema": X}}` value anywhere in a query body."""
    found: list[str] = []
    if isinstance(node, dict):
        term = node.get("term")
        if isinstance(term, dict) and "tenant_schema" in term:
            found.append(term["tenant_schema"])
        for v in node.values():
            found.extend(_tenant_schema_terms(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(_tenant_schema_terms(v))
    return found


@asynccontextmanager
async def _search_harness(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[AsyncClient, uuid.UUID, _RecordingES]]:
    from app.core.search import api as search_api

    es = _RecordingES()
    monkeypatch.setattr(search_api, "get_search_client", lambda: es)
    seeded = Seeded()
    try:
        operator = await _seed_tenant_user(engine, TEST_TENANT_SCHEMA, seeded=seeded)
        async with tenant_db_override(engine, TEST_TENANT_SCHEMA), _client() as c:
            yield c, operator, es
    finally:
        await seeded.cleanup(engine)


async def test_operator_search_never_returns_foreign_tenant_documents(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ES query always carries tenant_schema=<caller's schema>, derived from
    the tenant session — client-supplied slugs/params can't change it.

    Runs without Elasticsearch (the live end-to-end variant is
    tests/core/search/test_api.py, which skips when ES is unreachable)."""
    from app.core.search.registry import tenant_indices

    async with _search_harness(test_engine, monkeypatch) as (c, operator, es):
        attempts: list[tuple[dict[str, str], dict[str, str]]] = [
            ({"q": "grace"}, {}),
            ({"q": "grace", "tenant_schema": "tenant_beta"}, {}),
            ({"q": "grace"}, {"X-Tenant-Schema": "tenant_beta"}),
        ]
        for params, extra in attempts:
            r = await c.get(
                "/search", params=params, headers={**operator_headers(operator), **extra}
            )
            assert r.status_code == 200, r.text
        assert len(es.calls) == len(attempts)
        for call in es.calls:
            assert _tenant_schema_terms(call["body"]) == [TEST_TENANT_SCHEMA]
            assert set(call["index"].split(",")) <= set(tenant_indices())


@pytest.mark.parametrize("types", ["tenant", "tenants", "invoice", "platform_user"])
async def test_search_types_param_cannot_cross_audience(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, types: str
) -> None:
    """An operator naming only platform entity types gets no results and no
    platform index is ever queried (resolve_indices allow-list)."""
    async with _search_harness(test_engine, monkeypatch) as (c, operator, es):
        r = await c.get(
            "/search", params={"q": "grace", "types": types}, headers=operator_headers(operator)
        )
        assert r.status_code == 200, r.text
        assert r.json()["hits"] == []
        assert es.calls == [], f"types={types!r} reached Elasticsearch"


async def test_search_mixed_types_drop_the_foreign_half(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.search.registry import platform_indices

    async with _search_harness(test_engine, monkeypatch) as (c, operator, es):
        r = await c.get(
            "/search",
            params={"q": "grace", "types": "member,tenant,invoice"},
            headers=operator_headers(operator),
        )
        assert r.status_code == 200, r.text
        assert len(es.calls) == 1
        queried = set(es.calls[0]["index"].split(","))
        assert queried == {"sacco_members"}
        assert not queried & set(platform_indices())


# ── Notifications: mark-read on another recipient's event → 404 ──────────────


async def _seed_event(
    engine: AsyncEngine, *, platform: bool, kind: str, user_id: uuid.UUID, seeded: Seeded
) -> uuid.UUID:
    from app.core.notifications.models import (
        PlatformNotificationEvent,
        TenantNotificationEvent,
    )

    model = PlatformNotificationEvent if platform else TenantNotificationEvent
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        ev = model(
            event_code="system_announcement",
            recipient_kind=kind,
            recipient_user_id=user_id,
            channels=["in_app"],
            context={},
            status="sent",
        )
        s.add(ev)
        await s.flush()
        return seeded.track(ev)


async def _read_at(engine: AsyncEngine, *, platform: bool, event_id: uuid.UUID) -> Any:
    from app.core.notifications.models import (
        PlatformNotificationEvent,
        TenantNotificationEvent,
    )

    model = PlatformNotificationEvent if platform else TenantNotificationEvent
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        return await s.scalar(select(model.read_at).where(model.id == event_id))


async def test_notification_feed_cross_recipient_returns_404(
    test_engine: AsyncEngine,
) -> None:
    seeded = Seeded()
    try:
        m_a = await _seed_member(test_engine, TEST_TENANT_SCHEMA, email="n-a@example.com", seeded=seeded)
        m_b = await _seed_member(test_engine, TEST_TENANT_SCHEMA, email="n-b@example.com", seeded=seeded)
        op = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        p1 = await _seed_platform_user(test_engine, role="support", seeded=seeded)
        p2 = await _seed_platform_user(test_engine, role="support", seeded=seeded)

        ev = {
            "m_a": await _seed_event(test_engine, platform=False, kind="member", user_id=m_a, seeded=seeded),
            "m_b": await _seed_event(test_engine, platform=False, kind="member", user_id=m_b, seeded=seeded),
            "op": await _seed_event(test_engine, platform=False, kind="tenant_user", user_id=op, seeded=seeded),
            "p1": await _seed_event(test_engine, platform=True, kind="platform_user", user_id=p1, seeded=seeded),
            "p2": await _seed_event(test_engine, platform=True, kind="platform_user", user_id=p2, seeded=seeded),
        }

        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            # (route prefix, caller headers, foreign event ids, own event, is_platform)
            cases = [
                ("/member/notifications/me", member_headers(m_a), [ev["m_b"], ev["op"]], ev["m_a"], False),
                ("/notifications/me", operator_headers(op), [ev["m_a"], ev["m_b"]], ev["op"], False),
                ("/platform/notifications/me", platform_headers(p1), [ev["p2"]], ev["p1"], True),
            ]
            for prefix, hdr, foreign_ids, own_id, is_platform in cases:
                feed = await c.get(prefix, headers=hdr)
                assert feed.status_code == 200, feed.text
                feed_ids = {i["id"] for i in feed.json()}
                assert str(own_id) in feed_ids, f"positive control: {prefix} own event"
                assert not feed_ids & {str(f) for f in foreign_ids}, f"{prefix} feed leaked"

                for foreign in foreign_ids:
                    # Snapshot first: an earlier case may have let the event's
                    # OWN recipient mark it read. The rejected attempt must
                    # leave read_at exactly as it was.
                    before = await _read_at(test_engine, platform=is_platform, event_id=foreign)
                    r = await c.post(f"{prefix}/{foreign}/read", headers=hdr)
                    assert r.status_code == 404, (
                        f"{prefix} mark-read on another recipient's event → {r.status_code}"
                    )
                    after = await _read_at(test_engine, platform=is_platform, event_id=foreign)
                    assert after == before, f"{prefix} 404'd but still changed read_at"

                own = await c.post(f"{prefix}/{own_id}/read", headers=hdr)
                assert own.status_code == 204, f"positive control {prefix}: {own.text}"
    finally:
        await seeded.cleanup(test_engine)


# ── Approvals: tenant and platform queues never see each other's rows ────────


async def test_tenant_approvals_never_surface_platform_approval_requests(
    test_engine: AsyncEngine,
) -> None:
    from app.modules.maker_checker.models.platform import PlatformApprovalRequest
    from app.modules.maker_checker.models.tenant import TenantApprovalRequest

    seeded = Seeded()
    try:
        op = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        admin = await _seed_platform_user(test_engine, role="superuser", seeded=seeded)
        now = datetime.now(UTC)
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            plat = PlatformApprovalRequest(
                operation_type="tenant.cancel",
                payload={"isolation": "platform"},
                requested_by=admin,
                requested_at=now,
            )
            ten = TenantApprovalRequest(
                operation_type="credit.approve_application",
                payload={"isolation": "tenant"},
                requested_by=op,
                requested_at=now,
            )
            s.add_all([plat, ten])
            await s.flush()
            plat_id, ten_id = seeded.track(plat), seeded.track(ten)

        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            r = await c.get("/approvals", headers=operator_headers(op))
            assert r.status_code == 200, r.text
            ids = {a["id"] for a in r.json()}
            assert str(ten_id) in ids, "positive control: tenant request listed"
            assert str(plat_id) not in ids, "tenant /approvals leaked a platform request"
            r = await c.get(f"/approvals/{plat_id}", headers=operator_headers(op))
            assert r.status_code == 404

            # And the reverse: the platform queue never shows tenant rows.
            r = await c.get("/platform/approvals", headers=platform_headers(admin))
            assert r.status_code == 200, r.text
            ids = {a["id"] for a in r.json()}
            assert str(plat_id) in ids, "positive control: platform request listed"
            assert str(ten_id) not in ids, "/platform/approvals leaked a tenant request"
            r = await c.get(f"/platform/approvals/{ten_id}", headers=platform_headers(admin))
            assert r.status_code == 404
    finally:
        await seeded.cleanup(test_engine)


# ── Impersonation: shadow tenant_users are invisible to operator tooling ─────


async def test_impersonation_shadow_tenant_user_invisible_in_listing(
    test_engine: AsyncEngine,
) -> None:
    seeded = Seeded()
    try:
        tenant = await _ensure_test_tenant(test_engine, seeded=seeded)
        admin = await _seed_platform_user(test_engine, role="admin", seeded=seeded)
        real = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        shadow = await _seed_tenant_user(
            test_engine, TEST_TENANT_SCHEMA, seeded=seeded, impersonation_id=uuid.uuid4()
        )
        base = f"/platform/tenants/{tenant.id}/users"
        async with platform_db_override(test_engine), _client() as c:
            hdr = platform_headers(admin)
            r = await c.get(base, headers=hdr)
            assert r.status_code == 200, r.text
            ids = {u["id"] for u in r.json()}
            assert str(real) in ids, "positive control: real user listed"
            assert str(shadow) not in ids, "shadow tenant_user appeared in listing"

            own = await c.get(f"{base}/{real}", headers=hdr)
            assert own.status_code == 200, own.text
            for method, path, body in (
                ("GET", f"{base}/{shadow}", None),
                ("PATCH", f"{base}/{shadow}", {"full_name": "pwned"}),
                ("POST", f"{base}/{shadow}/password-reset", None),
            ):
                r = await c.request(
                    method, path, headers={**hdr, "Idempotency-Key": uuid.uuid4().hex}, json=body
                )
                assert r.status_code == 404, f"{method} {path} on a shadow → {r.status_code}"
    finally:
        await seeded.cleanup(test_engine)


# ── Support access: a SACCO admin decides only about their own SACCO ─────────


async def test_sacco_admin_cannot_see_or_decide_another_saccos_support_request(
    test_engine: AsyncEngine,
) -> None:
    from app.platform_.impersonations.models import SupportAccessRequest

    seeded = Seeded()
    try:
        own = await _ensure_test_tenant(test_engine, seeded=seeded)
        other = await _seed_tenant(test_engine, seeded=seeded)
        visitor = await _seed_platform_user(test_engine, role="support", seeded=seeded)
        admin = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        now = datetime.now(UTC)
        ids = {}
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            for name, tenant in (("own", own), ("other", other)):
                row = SupportAccessRequest(
                    tenant_id=tenant.id,
                    platform_user_id=visitor,
                    reason="Isolation suite request",
                    status="pending",
                    requested_at=now,
                    expires_at=now + timedelta(hours=1),
                )
                s.add(row)
                await s.flush()
                ids[name] = seeded.track(row)
        async with (
            tenant_db_override(test_engine, TEST_TENANT_SCHEMA),
            platform_db_override(test_engine),
            _client() as c,
        ):
            hdr = operator_headers(admin)
            listed = {r["id"] for r in (await c.get("/support-access", headers=hdr)).json()["requests"]}
            assert listed == {str(ids["own"])}
            for verb in ("approve", "reject"):
                r = await c.post(f"/support-access/requests/{ids['other']}/{verb}", headers=hdr)
                assert r.status_code == 404, f"{verb}: {r.text}"
            r = await c.post(f"/support-access/requests/{ids['own']}/reject", headers=hdr)
            assert r.status_code == 200, f"positive control: {r.text}"
    finally:
        await seeded.cleanup(test_engine)


# ── Staff roles: one SACCO's roles and staff are unknown to another ──────────


@pytest.mark.real_permissions
async def test_roles_of_another_sacco_are_out_of_reach(test_engine: AsyncEngine) -> None:
    schema = f"tenant_r{uuid.uuid4().hex[:8]}"
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        gone_with_schema = Seeded()
        there = await _seed_tenant_user(test_engine, schema, seeded=gone_with_schema)
        colleague = await _seed_tenant_user(test_engine, schema, seeded=gone_with_schema)
        headers = operator_headers(there)
        async with sacco(test_engine) as x:
            here = await x.staff("Cashier", is_admin=True)
            async with tenant_db_override(test_engine, schema):
                listed = (await x.c.get("/staff-roles", headers=headers)).json()
                roles = {r["name"]: r for r in listed}
                assert set(roles) == {"Manager", "Loan officer", "Cashier"}
                assert {r["holders"] for r in roles.values()} == {0}
                own = roles["Cashier"]["id"]
                theirs = str(x.roles["Cashier"])
                r = await x.c.get(f"/staff-roles/{theirs}", headers=headers)
                assert r.status_code == 404
                r = await x.c.get(f"/staff-roles/{own}", headers=headers)
                assert r.status_code == 200, f"positive control: {r.text}"
                for role, expected in ((theirs, 422), (own, 200)):
                    r = await x.c.put(
                        f"/staff/{colleague}/roles", json={"role_ids": [role]}, headers=headers
                    )
                    assert r.status_code == expected, r.text
                assert (await x.c.get(f"/staff/{here}", headers=headers)).status_code == 404
            for verb in ("GET", "DELETE"):
                assert (await x.call(here, verb, f"/staff-roles/{own}")).status_code == 404
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


# ── Reversals: and waivers: never from another SACCO ───────────


@pytest.mark.parametrize("what", ["reversal", "waiver"])
async def test_payments_and_fees_of_another_sacco_cannot_be_reversed_or_waived(
    test_engine: AsyncEngine, books: Books, what: str  # noqa: F811
) -> None:
    schema = f"tenant_r{uuid.uuid4().hex[:8]}"
    ann = await books.member("Ann")
    body = {"reason": "Entered twice", "idempotency_key": "isolation-1"}
    if what == "reversal":
        payment = await books.paid_in(ann, "500")
        url = "/reversals"
        body |= {"kind": "savings_transaction", "transaction_id": str(payment)}
    else:
        url = f"/fees/assessments/{await books.fee(ann, '500')}/waive"
    seeded = Seeded()
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        there = await _seed_tenant_user(test_engine, schema, seeded=Seeded())
        here = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        async with _client() as c:
            async with tenant_db_override(test_engine, schema):
                r = await c.post(url, json=body, headers=operator_headers(there))
                assert r.status_code == 404, r.text
            async with tenant_db_override(test_engine, TEST_TENANT_SCHEMA):
                r = await c.post(url, json=body, headers=operator_headers(here))
                assert r.status_code == 202, f"positive control: {r.text}"
            approve = f"/approvals/{r.json()['approval_request_id']}/approve"
            async with tenant_db_override(test_engine, schema):
                r = await c.post(approve, json={}, headers=operator_headers(there))
                assert r.status_code in (400, 404), r.text
        assert await books.all(
            select(JournalEntry.id).where(
                JournalEntry.reversal_of_id.is_not(None)
                | JournalEntry.reference.startswith("FEE-WAIVE-"))) == []
    finally:
        await seeded.cleanup(test_engine)
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


# ── Member details: only the member's own SACCO can change them ──────────────


async def test_member_details_cannot_be_changed_from_another_sacco(
    test_engine: AsyncEngine,
) -> None:
    schema = f"tenant_r{uuid.uuid4().hex[:8]}"
    seeded = Seeded()
    async with test_engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        run_tenant_migrations(schema)
        there = await _seed_tenant_user(test_engine, schema, seeded=Seeded())
        here = await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        ann = await _seed_member(
            test_engine, TEST_TENANT_SCHEMA, email="iso-details@example.com", seeded=seeded
        )
        contact = {"values": {"phone": "+256799999999"}, "seen": {"phone": None}}
        identity = {
            "values": {"full_name": "Hannah"}, "seen": {"full_name": "Isolation iso-details@example.com"},
            "reason": "Checked the ID card", "idempotency_key": "isolation-details",
        }
        calls = (("PATCH", f"/members/{ann}", contact, 200),
                 ("POST", f"/members/{ann}/identity-changes", identity, 202))
        async with _client() as c:
            async with tenant_db_override(test_engine, schema):
                for verb, url, body, _ in calls:
                    r = await c.request(verb, url, json=body, headers=operator_headers(there))
                    assert r.status_code == 404, r.text
            async with tenant_db_override(test_engine, TEST_TENANT_SCHEMA):
                for verb, url, body, expected in calls:
                    r = await c.request(verb, url, json=body, headers=operator_headers(here))
                    assert r.status_code == expected, f"positive control: {r.text}"
            approve = f"/approvals/{r.json()['approval_request_id']}/approve"
            async with tenant_db_override(test_engine, schema):
                r = await c.post(approve, json={}, headers=operator_headers(there))
                assert r.status_code in (400, 404), r.text
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            name = await s.scalar(select(Member.full_name).where(Member.id == ann))
        assert name == "Isolation iso-details@example.com"
    finally:
        async with _tenant_session(test_engine, TEST_TENANT_SCHEMA) as s:
            await s.execute(text(
                "DELETE FROM approval_requests WHERE operation_type = 'members.change_identity'"))
        await seeded.cleanup(test_engine)
        async with test_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
