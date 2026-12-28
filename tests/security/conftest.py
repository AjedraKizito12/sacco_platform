"""Shared helpers for the Phase 9 isolation suite (tests/security/).

Stub auth only: the suite's conftest pins *_AUTH_MODE=stub before import, so
live HTTP never reaches the JWT deps (those are unit-tested in
tests/modules/iam/test_dependencies.py). Members authenticate with
X-Member-Actor-ID + X-Tenant-Slug.

Data is seeded directly via the ORM into the suite's single tenant schema
(`tenant_test`) and every seeded row is tracked and deleted afterwards — no
blanket table wipes, so other suites' rows are never touched.

All helpers are plain functions / context managers used INSIDE the test body.
Async yield fixtures run on the session event loop while tests run on their
own, so a connection opened in a fixture and used in a test trips asyncpg's
"another operation is in progress" (see tests/platform_/security/conftest.py).
"""
from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import Base, get_tenant_session
from app.main import app, lifespan
from app.modules.credit.models import Loan, LoanApplication, LoanProduct
from app.modules.exports.models import MemberExport
from app.modules.fees.models import FeeAssessment, FeeType
from app.modules.ledger.models import ChartOfAccount, JournalEntry
from app.modules.members.models import Member
from app.modules.savings.models import SavingsAccount, SavingsProduct
from app.modules.shares.models import MemberShareAccount, ShareProduct
from tests.ledger_lock import allow_ledger_cleanup

TEST_TENANT_SCHEMA = "tenant_test"
TEST_TENANT_SLUG = "test-tenant"


def _factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def _tenant_session(engine: AsyncEngine, schema: str) -> AsyncIterator[AsyncSession]:
    async with _factory(engine)() as s, s.begin():
        await s.execute(text(f"SET LOCAL search_path TO {schema}, platform"))
        yield s


@asynccontextmanager
async def tenant_db_override(engine: AsyncEngine, schema: str) -> AsyncIterator[None]:
    """Point get_tenant_session at `schema` on the test engine for the block."""
    factory = _factory(engine)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(text(f"SET LOCAL search_path TO {schema}, platform"))
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_tenant_session] = _override
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_tenant_session, None)


@asynccontextmanager
async def _client() -> AsyncIterator[AsyncClient]:
    """App client with lifespan, scoped to the test body's event loop.

    The rate limiter is switched off for the block. Every stub-auth request
    from the ASGI test client shares ONE anonymous Redis bucket
    (`rl:anonymous_default:ip:127.0.0.1`) that outlives the test run, so this
    request-heavy suite would otherwise 429 itself and any suite that runs
    after it. Isolation, not throttling, is under test here — the limiter has
    its own suite (tests/core/rate_limit/). The middleware reads
    `get_settings()` per request, so env + cache_clear takes effect at once.
    """
    previous = os.environ.get("RATE_LIMIT_ENABLED")
    os.environ["RATE_LIMIT_ENABLED"] = "false"
    get_settings.cache_clear()
    try:
        async with lifespan(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            yield c
    finally:
        if previous is None:
            os.environ.pop("RATE_LIMIT_ENABLED", None)
        else:
            os.environ["RATE_LIMIT_ENABLED"] = previous
        get_settings.cache_clear()


def member_headers(member_id: uuid.UUID, slug: str = TEST_TENANT_SLUG) -> dict[str, str]:
    return {"X-Member-Actor-ID": str(member_id), "X-Tenant-Slug": slug}


# ── Seeding ──────────────────────────────────────────────────────────────────


@dataclass
class Seeded:
    """Rows inserted by a test, deleted in reverse insertion order on cleanup."""

    rows: list[tuple[type[Base], uuid.UUID]] = field(default_factory=list)

    def track(self, obj: Base) -> uuid.UUID:
        obj_id: uuid.UUID = obj.id  # type: ignore[attr-defined]
        self.rows.append((type(obj), obj_id))
        return obj_id

    async def cleanup(self, engine: AsyncEngine, schema: str = TEST_TENANT_SCHEMA) -> None:
        async with _tenant_session(engine, schema) as s:
            # Seeded rows may include journal entries; let this cleanup past
            # the ledger append-only lock (test-only, lapses at commit).
            await allow_ledger_cleanup(s)
            for model, obj_id in reversed(self.rows):
                await s.execute(delete(model).where(model.id == obj_id))  # type: ignore[attr-defined]


async def _seed_member(
    engine: AsyncEngine,
    schema: str,
    *,
    email: str,
    seeded: Seeded,
) -> uuid.UUID:
    """A login-capable member: status=active, portal_enabled=true."""
    async with _tenant_session(engine, schema) as s:
        m = Member(
            member_number=f"SEC-{uuid.uuid4().hex[:8]}",
            full_name=f"Isolation {email}",
            date_of_birth=date(1990, 1, 1),
            gender="other",
            email=email,
            status="active",
            portal_enabled=True,
        )
        s.add(m)
        await s.flush()
        return seeded.track(m)


@dataclass
class Products:
    gl_id: uuid.UUID
    savings_product_id: uuid.UUID
    share_product_id: uuid.UUID
    loan_product_id: uuid.UUID
    fee_type_id: uuid.UUID


async def _seed_products(engine: AsyncEngine, schema: str, *, seeded: Seeded) -> Products:
    tag = uuid.uuid4().hex[:8]
    async with _tenant_session(engine, schema) as s:
        gl = ChartOfAccount(code=f"SEC-{tag}", name="Isolation GL", account_type="liability")
        s.add(gl)
        await s.flush()
        sp = SavingsProduct(
            name=f"Iso Savings {tag}", interest_rate=Decimal("0"), liability_account_id=gl.id
        )
        shp = ShareProduct(
            name=f"Iso Shares {tag}", par_value=Decimal("1000"), share_capital_account_id=gl.id
        )
        lp = LoanProduct(
            name=f"Iso Loan {tag}",
            interest_method="flat",
            annual_interest_rate=Decimal("12"),
            repayment_frequency="monthly",
            max_term_periods=12,
            min_amount=Decimal("1000"),
            max_amount=Decimal("1000000"),
            disbursement_destinations=["cash"],
            gl_principal_receivable_code=gl.code,
            gl_interest_receivable_code=gl.code,
            gl_interest_income_code=gl.code,
        )
        ft = FeeType(
            code=f"SEC_{tag}",
            name="Isolation fee",
            applicable_to="member",
            amount=Decimal("500"),
            currency="UGX",
            trigger_kind="manual",
            gl_income_account_code=gl.code,
            gl_receivable_account_code=gl.code,
        )
        s.add_all([sp, shp, lp, ft])
        await s.flush()
        for obj in (gl, sp, shp, lp, ft):
            seeded.track(obj)
        return Products(gl.id, sp.id, shp.id, lp.id, ft.id)


@dataclass
class MemberData:
    member_id: uuid.UUID
    savings_account_id: uuid.UUID
    share_account_id: uuid.UUID
    loan_id: uuid.UUID
    fee_assessment_id: uuid.UUID
    export_id: uuid.UUID


async def _seed_member_data(
    engine: AsyncEngine,
    schema: str,
    member_id: uuid.UUID,
    products: Products,
    *,
    seeded: Seeded,
) -> MemberData:
    """One row per member-facing surface: savings, shares, loan, fee, ready export."""
    tag = uuid.uuid4().hex[:8]
    async with _tenant_session(engine, schema) as s:
        sa = SavingsAccount(
            member_id=member_id,
            savings_product_id=products.savings_product_id,
            product_name="Iso Savings",
            interest_rate=Decimal("0"),
            minimum_balance=Decimal("0"),
            liability_account_id=products.gl_id,
        )
        sh = MemberShareAccount(member_id=member_id, share_product_id=products.share_product_id)
        app_row = LoanApplication(
            loan_product_id=products.loan_product_id,
            member_id=member_id,
            requested_amount=Decimal("5000"),
            requested_term_periods=6,
            disbursement_destination="cash",
            idempotency_key=f"sec-app-{tag}",
        )
        je = JournalEntry(
            reference=f"SEC-{tag}",
            description="isolation-suite fee FK target",
            posted_by=uuid.uuid4(),
            idempotency_key=f"sec-je-{tag}",
        )
        s.add_all([sa, sh, app_row, je])
        await s.flush()
        loan = Loan(
            loan_reference=f"SEC-L-{tag}",
            loan_application_id=app_row.id,
            loan_product_id=products.loan_product_id,
            member_id=member_id,
            status="disbursed",
            principal_amount=Decimal("5000"),
            interest_method="flat",
            annual_interest_rate=Decimal("12"),
            repayment_frequency="monthly",
            term_periods=6,
            repayment_allocation="INTEREST_PRINCIPAL",
            disbursement_destination="cash",
            gl_principal_receivable_id=products.gl_id,
            gl_interest_receivable_id=products.gl_id,
            gl_interest_income_id=products.gl_id,
            gl_disbursement_account_id=products.gl_id,
            disbursed_by=uuid.uuid4(),
            idempotency_key=f"sec-loan-{tag}",
        )
        fee = FeeAssessment(
            fee_type_id=products.fee_type_id,
            target_type="member",
            target_id=member_id,
            period_start=date(2026, 1, 1),
            amount=Decimal("500"),
            currency="UGX",
            journal_entry_id=je.id,
        )
        now = datetime.now(UTC)
        export = MemberExport(
            member_id=member_id,
            requested_by_type="member",
            requested_by_id=member_id,
            export_type="full_record",
            format="csv",
            status="ready",
            file_bytes=f"secret-for-{member_id}".encode(),
            file_name=f"export-{tag}.csv",
            file_size_bytes=32,
            available_until=now + timedelta(days=30),
            completed_at=now,
            idempotency_key=f"sec-exp-{tag}",
        )
        s.add_all([loan, fee, export])
        await s.flush()
        for obj in (sa, sh, app_row, je, loan, fee, export):
            seeded.track(obj)
        return MemberData(member_id, sa.id, sh.id, loan.id, fee.id, export.id)


# ── Task 7: tenants, platform/tenant users, session overrides ────────────────


@dataclass
class TenantInfo:
    id: uuid.UUID
    slug: str
    schema: str


async def _seed_tenant(
    engine: AsyncEngine, *, seeded: Seeded, schema: str | None = None
) -> TenantInfo:
    """Insert a platform.tenants row (direct insert, not the provisioning flow).

    With no `schema`, the row points at a schema that does not exist — enough
    for platform-side surfaces (billing) that key on tenant_id only.
    """
    from app.platform_.models import Tenant

    now = datetime.now(UTC)
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        t = Tenant(
            slug=f"iso-{uuid.uuid4().hex[:8]}",
            schema_name=schema or f"tenant_iso{uuid.uuid4().hex[:8]}",
            name="Isolation Tenant",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        s.add(t)
        await s.flush()
        seeded.track(t)
        return TenantInfo(t.id, t.slug, t.schema_name)


async def _ensure_test_tenant(engine: AsyncEngine, *, seeded: Seeded) -> TenantInfo:
    """The platform.tenants row for the suite's real schema (`test-tenant`).

    Reused when another suite already created it (then NOT tracked, so we
    never delete a row we didn't create).
    """
    from sqlalchemy import select

    from app.platform_.models import Tenant

    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        existing = await s.scalar(select(Tenant).where(Tenant.slug == TEST_TENANT_SLUG))
        if existing is not None:
            return TenantInfo(existing.id, existing.slug, existing.schema_name)
        now = datetime.now(UTC)
        t = Tenant(
            slug=TEST_TENANT_SLUG,
            schema_name=TEST_TENANT_SCHEMA,
            name="Test Tenant",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        s.add(t)
        await s.flush()
        seeded.track(t)
        return TenantInfo(t.id, t.slug, t.schema_name)


async def _seed_platform_user(
    engine: AsyncEngine, *, role: str, seeded: Seeded
) -> uuid.UUID:
    from app.platform_.models import PlatformUser

    now = datetime.now(UTC)
    async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
        u = PlatformUser(
            email=f"iso-{role}-{uuid.uuid4().hex[:8]}@test.example",
            full_name="Isolation Platform User",
            is_active=True,
            is_superuser=role == "superuser",
            role=role,
            created_at=now,
            updated_at=now,
        )
        s.add(u)
        await s.flush()
        return seeded.track(u)


async def _seed_tenant_user(
    engine: AsyncEngine,
    schema: str,
    *,
    seeded: Seeded,
    impersonation_id: uuid.UUID | None = None,
    is_admin: bool = True,
) -> uuid.UUID:
    from app.modules.iam.tenant_users.models import TenantUser

    now = datetime.now(UTC)
    async with _tenant_session(engine, schema) as s:
        u = TenantUser(
            email=f"iso-op-{uuid.uuid4().hex[:8]}@test.example",
            full_name="Isolation Operator",
            is_active=True,
            is_admin=is_admin,
            impersonation_id=impersonation_id,
            created_at=now,
            updated_at=now,
        )
        s.add(u)
        await s.flush()
        return seeded.track(u)


def operator_headers(user_id: uuid.UUID, slug: str = TEST_TENANT_SLUG) -> dict[str, str]:
    return {"X-Tenant-Actor-ID": str(user_id), "X-Tenant-Slug": slug}


def platform_headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Platform-Actor-ID": str(user_id)}


@asynccontextmanager
async def platform_db_override(engine: AsyncEngine) -> AsyncIterator[None]:
    """Point get_platform_session and get_session_for_tenant_schema at the test engine.

    The per-tenant-schema session always binds `tenant_test` (the only schema
    with tables in this suite), whatever tenant_id the route receives.
    """
    from app.core.db import get_platform_session, get_session_for_tenant_schema

    factory = _factory(engine)

    async def _platform() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            await session.execute(text("SET LOCAL search_path TO platform"))
            session.sync_session.info["is_platform"] = True
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def _tenant_schema(tenant_id: uuid.UUID) -> AsyncGenerator[AsyncSession, None]:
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

    app.dependency_overrides[get_platform_session] = _platform
    app.dependency_overrides[get_session_for_tenant_schema] = _tenant_schema
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_platform_session, None)
        app.dependency_overrides.pop(get_session_for_tenant_schema, None)
