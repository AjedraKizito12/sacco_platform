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

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    MemberData,
    Seeded,
    _client,
    _seed_member,
    _seed_member_data,
    _seed_products,
    member_headers,
    tenant_db_override,
)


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
