import base64
import os
import uuid
from collections.abc import AsyncGenerator

import pytest
import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://sacco:sacco@localhost:5433/sacco_test")


def _assert_test_database(url: str) -> None:
    """Refuse to run against anything but a ``*_test`` database.

    The session teardown DROPs the ``platform`` schema, so a DATABASE_URL
    exported in the shell (e.g. the dev DB) would be wiped. ``make test``
    strips it; a bare ``pytest`` does not.
    """
    from sqlalchemy.engine import make_url

    database = make_url(url).database or ""
    if not database.endswith("_test"):
        pytest.exit(
            f"Refusing to run tests against database {database!r}: DATABASE_URL must "
            "name a *_test database (the suite drops the platform schema). Use "
            "`make test` or `env -u DATABASE_URL pytest`.",
            returncode=2,
        )


_assert_test_database(os.environ["DATABASE_URL"])
os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-not-used-in-production")
os.environ.setdefault("PLATFORM_BOOTSTRAP_EMAIL", "admin@test.example")
# Force stub mode regardless of shell env or .env file — tests are written for stub auth.
os.environ["PLATFORM_AUTH_MODE"] = "stub"
os.environ["TENANT_AUTH_MODE"] = "stub"
os.environ["MEMBER_AUTH_MODE"] = "stub"
# Force the rate limiter off. Stub auth sends no JWT, so every test request
# is "anonymous from 127.0.0.1" and would share ONE 60/min bucket
# (rl:anonymous_default:ip:127.0.0.1) that also persists in Redis between
# runs, so request-heavy suites 429 depending on what ran before them.
# tests/core/rate_limit/test_middleware.py opts back in per test.
os.environ["RATE_LIMIT_ENABLED"] = "false"
# Tests get their own Redis database (default: db 15 on the local Redis), so
# they never touch the dev stack's db 0 (sessions, caches, rate-limit buckets
# and the Celery broker, which also uses REDIS_URL). Forced rather than
# setdefault because the dev shell/.env exports REDIS_URL=.../0. Override
# with TEST_REDIS_URL.
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("JWT_KEK", base64.b64encode(b"\x01" * 32).decode())

# Never let a developer's .env turn on real email during tests.
os.environ["NOTIFY_EMAIL_PROVIDER"] = "null"
os.environ["NOTIFY_SMS_PROVIDER"] = "null"

TEST_TENANT_SCHEMA = "tenant_test"


@pytest.fixture(scope="session", autouse=True)
def _clean_test_redis() -> None:
    """Start every run from an empty test Redis database (no stale sessions,
    caches or rate-limit buckets from a previous run). Refuses db 0, which is
    the dev stack's database. Skips silently when Redis is down; the app
    fails open/degrades without it, and tests that need it fail on their own."""
    from urllib.parse import urlparse

    import redis

    url = os.environ["REDIS_URL"]
    db = (urlparse(url).path or "/0").lstrip("/") or "0"
    if db == "0":
        raise RuntimeError(f"Refusing to flush Redis db 0 for tests ({url}); set TEST_REDIS_URL")
    try:
        client = redis.Redis.from_url(url)
        client.flushdb()
        client.close()
    except redis.ConnectionError:
        pass
TEST_TENANT_SLUG = "test-tenant"

# ── structlog: silence during tests unless DEBUG ──────────────────────────────
structlog.configure(
    wrapper_class=structlog.make_filtering_bound_logger(40),  # ERROR level
    logger_factory=structlog.PrintLoggerFactory(),
)


@pytest.fixture(autouse=True)
def _staff_may_do_everything(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Most tests use a staff account (or a made-up actor id) only to get past
    sign-in, so by default every permission is held. Tests about who may do what
    carry ``@pytest.mark.real_permissions`` and get the real rules."""
    if request.node.get_closest_marker("real_permissions"):
        return
    from app.modules.iam.permissions import ALL
    from app.modules.iam.roles import access
    from app.modules.iam.tenant_users.models import TenantUser

    async def everything(*_args: object) -> frozenset[str]:
        return ALL

    async def every_active_staff(session: AsyncSession, _permission: str) -> list[TenantUser]:
        rows = await session.scalars(
            select(TenantUser).where(
                TenantUser.is_active.is_(True), TenantUser.impersonation_id.is_(None)
            )
        )
        return list(rows)

    # Callers look these up on the module at call time.
    monkeypatch.setattr(access, "permissions_of", everything)
    monkeypatch.setattr(access, "permissions_of_id", everything)
    monkeypatch.setattr(access, "staff_who_can", every_active_staff)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
async def test_engine() -> AsyncGenerator[AsyncEngine, None]:
    """One engine per test session. Schemas created once; dropped on teardown."""
    import app.core.notifications.models  # noqa: F401 — registers notification tables in Base.metadata
    import app.core.outbox.models  # noqa: F401 — registers TenantOutboxEvent/PlatformOutboxEvent in Base.metadata
    import app.core.search.models  # noqa: F401 — registers SearchIndexState (platform.search_index_state)
    import app.modules.credit.models  # noqa: F401 — registers credit tables in Base.metadata
    import app.modules.exports.models  # noqa: F401 — registers MemberExport in Base.metadata
    import app.modules.fees.models  # noqa: F401 — registers fee tables in Base.metadata
    import app.modules.iam.keys.models  # noqa: F401 — registers JwtSigningKey in Base.metadata
    import app.modules.iam.roles.models  # noqa: F401 — registers staff role tables in Base.metadata
    import app.modules.iam.sessions.models  # noqa: F401 — registers PlatformSession, TenantSession in Base.metadata
    import app.modules.iam.tenant_users.models  # noqa: F401 — registers TenantUser in Base.metadata
    import app.modules.ledger.models  # noqa: F401 — registers ledger tables in Base.metadata
    import app.modules.maker_checker.models.platform  # noqa: F401 — registers platform approval_requests in Base.metadata
    import app.modules.maker_checker.models.tenant  # noqa: F401 — registers approval_requests in Base.metadata
    import app.modules.members.models  # noqa: F401 — registers members table in Base.metadata
    import app.modules.organization.models  # noqa: F401 — registers OrganizationProfile in Base.metadata
    import app.modules.reporting.models  # noqa: F401 — registers reporting tables in Base.metadata
    import app.modules.savings.models  # noqa: F401 — registers savings tables in Base.metadata
    import app.modules.shares.models  # noqa: F401 — registers shares tables in Base.metadata
    import app.platform_.billing.models  # noqa: F401 — registers billing tables in Base.metadata
    import app.platform_.impersonations.models  # noqa: F401 — registers SupportImpersonation in Base.metadata
    import app.platform_.kyc.models  # noqa: F401 — registers SaccoKycRequirement in Base.metadata
    import app.platform_.models  # noqa: F401 — registers Tenant, PlatformUser in Base.metadata
    import app.platform_.ops.models  # noqa: F401 — registers BackupRun, BackupVerification in Base.metadata
    import app.platform_.security.models  # noqa: F401 — registers DependencyScanResult, SecurityIncident in Base.metadata
    from app.core.db import Base  # noqa: F401 — triggers metadata registration
    from app.modules.ledger.append_only import install_statements
    from app.platform_.billing.invoice_sequence import (
        INSTALL_STATEMENTS as INVOICE_SEQ_STATEMENTS,
    )

    url = os.environ["DATABASE_URL"]
    _assert_test_database(url)
    engine = create_async_engine(url, echo=False, poolclass=NullPool)

    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS platform"))
        await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {TEST_TENANT_SCHEMA}"))
        # Platform tables have schema="platform" in __table_args__ → created there.
        # Tenant tables have no schema → created wherever search_path points.
        await conn.execute(
            text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform")
        )
        await conn.run_sync(Base.metadata.create_all)
        # Same append-only lock tenant migration 021 installs, so app code that
        # rewrites a money row fails here exactly as it would in production.
        # Cleanups that delete fixtures use tests/ledger_lock.allow_ledger_cleanup.
        for statement in install_statements():
            await conn.execute(text(statement))
        # Platform migration 017's invoice-number function (not in metadata).
        for statement in INVOICE_SEQ_STATEMENTS:
            await conn.execute(text(statement))
        # Create tenant sequences that are not part of SQLAlchemy metadata
        await conn.execute(
            text(f"CREATE SEQUENCE IF NOT EXISTS {TEST_TENANT_SCHEMA}.member_number_seq START 1")
        )
        await conn.execute(
            text(f"CREATE SEQUENCE IF NOT EXISTS {TEST_TENANT_SCHEMA}.loan_number_seq START 1")
        )
        await conn.execute(
            text(f"CREATE SEQUENCE IF NOT EXISTS {TEST_TENANT_SCHEMA}.payroll_batch_number_seq START 1")
        )
        await conn.execute(
            text(f"CREATE SEQUENCE IF NOT EXISTS {TEST_TENANT_SCHEMA}.manual_journal_number_seq START 1")
        )
        # processed_events is Alembic-only DDL (not in Base.metadata) — create manually.
        await conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {TEST_TENANT_SCHEMA}.processed_events ("
                "  event_id UUID NOT NULL,"
                "  consumer_name TEXT NOT NULL,"
                "  processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
                "  PRIMARY KEY (event_id, consumer_name)"
                ")"
            )
        )
        await conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS platform.processed_events ("
                "  event_id UUID NOT NULL,"
                "  consumer_name TEXT NOT NULL,"
                "  processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
                "  PRIMARY KEY (event_id, consumer_name)"
                ")"
            )
        )

    # Repoint app.core.db.AsyncSessionFactory at the test engine so that
    # any code path which opens an internal cross-schema session
    # (e.g. ImpersonationService.mint_tenant_token) uses the same engine
    # the tests are running on. Otherwise the prod engine's pooled
    # connections get bound to a different event loop and asyncpg fails
    # with "Task ... attached to a different loop".
    import app.core.db as _core_db

    _core_db.AsyncSessionFactory = async_sessionmaker(  # type: ignore[assignment]
        engine, expire_on_commit=False
    )

    yield engine

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_TENANT_SCHEMA} CASCADE"))
            await conn.execute(text("DROP SCHEMA IF EXISTS platform CASCADE"))
    finally:
        await engine.dispose()


@pytest.fixture
async def platform_session(test_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Rolled-back platform session per test.

    Binds the AsyncSession to a single connection whose outer transaction is
    rolled back on teardown. This avoids the asyncpg protocol-state error that
    occurs when session.flush() is called inside a long-lived
    async with session.begin() context in pytest-asyncio ≥0.21 with a
    session-scoped event loop.
    """
    async with test_engine.connect() as conn:
        await conn.begin()
        await conn.execute(text("SET LOCAL search_path TO platform"))
        session = AsyncSession(bind=conn, expire_on_commit=False)
        session.sync_session.info["is_platform"] = True
        try:
            yield session
        finally:
            await session.close()
            await conn.rollback()


@pytest.fixture
async def tenant_session(test_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Rolled-back tenant session per test.

    Binds the AsyncSession to a single connection whose outer transaction is
    rolled back on teardown. This avoids the asyncpg protocol-state error that
    occurs when session.flush() is called inside a long-lived
    async with session.begin() context in pytest-asyncio ≥0.21 with a
    session-scoped event loop.
    """
    async with test_engine.connect() as conn:
        await conn.begin()
        await conn.execute(
            text(f"SET LOCAL search_path TO {TEST_TENANT_SCHEMA}, platform")
        )
        session = AsyncSession(bind=conn, expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await conn.rollback()


@pytest.fixture
async def tenant_actor_id(test_engine: AsyncEngine) -> uuid.UUID:
    """Insert a tenant_users row (idempotent) and return its id.

    Required because CurrentTenantUser (used by every protected route) in
    stub mode validates the X-Tenant-Actor-ID header against this table.
    Module integration-test fixtures should depend on this fixture and pass
    its value as the X-Tenant-Actor-ID header.
    """
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(
            text(f"SET LOCAL search_path TO {TEST_TENANT_SCHEMA}, platform")
        )
        existing = (
            await session.execute(
                text(
                    "SELECT id FROM tenant_users WHERE email = 'test-actor@example.com'"
                )
            )
        ).scalar()
        if existing is not None:
            return existing
        new_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO tenant_users "
                "(id, email, full_name, is_active, is_admin, created_at, updated_at) "
                "VALUES (:id, 'test-actor@example.com', 'Test Actor', "
                "true, true, now(), now())"
            ),
            {"id": new_id},
        )
        await session.commit()
        return new_id
