import re
import uuid  # noqa: TC003 — used at runtime by FastAPI path-param injection
from collections.abc import AsyncGenerator
from datetime import date
from typing import Annotated, cast

import structlog
from fastapi import Depends, HTTPException, Request
from redis.asyncio import Redis
from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, SessionTransaction

from app.core.config import get_settings

settings = get_settings()

_SLUG_RE = re.compile(r"^[a-z0-9-]{1,40}$")
_SCHEMA_RE = re.compile(r"^tenant_[a-z0-9_]{1,40}$")

_log = structlog.get_logger(__name__)

engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    echo=False,
)

AsyncSessionFactory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def _resolve_tenant_schema(slug: str, redis_client: Redis) -> str:
    """Return schema_name for slug, using Redis as a 5-minute cache."""
    cache_key = f"tenant:slug:{slug}:schema"
    cached: bytes | None = await redis_client.get(cache_key)
    if cached is not None:
        return cached.decode()

    # Cache miss: query platform.tenants using a fully-qualified table name
    # so no search_path manipulation is required on this connection.
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT schema_name FROM platform.tenants"
                " WHERE slug = :slug AND is_active = true"
            ),
            {"slug": slug},
        )
        row = result.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail=f"Tenant '{slug}' not found")

    schema_name: str = row[0]
    await redis_client.setex(cache_key, 300, schema_name)
    return schema_name


READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def _check_offboarding_gate(slug: str, method: str) -> None:
    """Reject requests against tenants in an offboarding lifecycle state.

    Runs before the subscription gate. Offboarding never sets is_active=false,
    so a read_only tenant stays resolvable — access is governed here by
    lifecycle_state, not is_active:
        active (or no row) → allow
        read_only          → allow reads (GET/HEAD/OPTIONS), else 403
        cancelled          → 403 Forbidden
        archived           → 403 Forbidden
        hard_deleted       → 403 Forbidden

    Raises:
        HTTPException(403): read_only write, or cancelled/archived/hard_deleted.
    """
    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT lifecycle_state FROM platform.tenants WHERE slug = :slug"),
            {"slug": slug},
        )
        row = result.fetchone()
    if row is None:
        # Defensive — _resolve_tenant_schema already 404s for missing tenants.
        return

    state: str = row[0]
    if state == "active":
        return
    if state == "read_only":
        if method in READ_METHODS:
            return
        raise HTTPException(
            status_code=403, detail="Tenant is read-only (offboarding)."
        )
    # cancelled | archived | hard_deleted
    raise HTTPException(status_code=403, detail="Tenant has been offboarded.")


async def _check_subscription_gate(slug: str) -> None:
    """Reject requests for tenants whose subscription has lapsed.

    Reads platform.tenants.subscription_status and (for past_due) the
    grace_period_ends_at on the current subscription, then maps to:
        pending / trialing / active → allow
        past_due within grace        → allow
        past_due past grace          → 402 Payment Required
        suspended                    → 403 Forbidden
        cancelled                    → 403 Forbidden

    Raises:
        HTTPException(402): past_due, grace_period_ends_at < today
        HTTPException(403): suspended or cancelled
    """
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT t.subscription_status, s.grace_period_ends_at "
                "FROM platform.tenants t "
                "LEFT JOIN platform.subscriptions s "
                "  ON t.current_subscription_id = s.id "
                "WHERE t.slug = :slug AND t.is_active = true"
            ),
            {"slug": slug},
        )
        row = result.fetchone()
    if row is None:
        # Defensive — should be unreachable because _resolve_tenant_schema
        # already raised 404 for missing tenants.
        return

    status: str = row[0]
    grace_end: date | None = cast("date | None", row[1])

    if status in {"pending", "trialing", "active"}:
        return
    if status == "past_due":
        if grace_end is None or grace_end >= date.today():
            return
        raise HTTPException(
            status_code=402,
            detail=(
                "Subscription past due and grace period has expired. "
                "Please settle the outstanding invoice to restore access."
            ),
        )
    if status in {"suspended", "cancelled"}:
        raise HTTPException(
            status_code=403,
            detail=f"Subscription status is '{status}'; access denied.",
        )
    # Defensive — any unexpected status is treated as a fail-closed error.
    _log.error("subscription_gate.unknown_status", slug=slug, status=status)
    raise HTTPException(status_code=403, detail="Subscription state invalid")


async def _look_in(session: AsyncSession, search_path: str) -> None:
    """Point the session at ``search_path`` for as long as it lives.

    ``SET LOCAL`` ends with the transaction, so work done after a commit in the
    middle of a request (a payroll batch commits after every line) would no longer
    find the SACCO's tables. Setting it again whenever a transaction begins fixes
    that, and the setting still can't leak to the next user of the connection.
    ``search_path`` must be validated by the caller.
    """
    statement = text(f"SET LOCAL search_path TO {search_path}")

    @event.listens_for(session.sync_session, "after_begin")
    def _again(_session: Session, transaction: SessionTransaction, connection: Connection) -> None:
        if not transaction.nested:
            connection.execute(statement)

    await session.execute(statement)


async def get_tenant_session(
    request: Request,
) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yield an AsyncSession scoped to the request tenant.

    Reads the tenant slug from the configured header, looks up schema_name via
    Redis-backed cache, validates it, then executes
    SET LOCAL search_path TO <schema_name>, platform
    before yielding.
    """
    slug: str | None = request.headers.get(settings.tenant_header)
    if not slug:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required header: {settings.tenant_header}",
        )

    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Invalid tenant slug: must match ^[a-z0-9-]{1,40}$",
        )

    redis_client: Redis = request.app.state.redis
    schema_name = await _resolve_tenant_schema(slug, redis_client)

    # Offboarding gate — runs before the subscription gate. Method-aware:
    # read_only tenants allow reads but block writes.
    await _check_offboarding_gate(slug, request.method)

    # Subscription gate — runs on every tenant-scoped request.
    await _check_subscription_gate(slug)

    # Defense in depth: validate the schema_name we got from our own DB.
    if not _SCHEMA_RE.match(schema_name):
        _log.error(
            "Resolved schema_name failed validation — possible data corruption",
            slug=slug,
            schema_name=schema_name,
        )
        raise HTTPException(status_code=500, detail="Internal configuration error")

    # schema_name is validated against ^tenant_[a-z0-9_]{1,40}$ — safe to interpolate.
    async with AsyncSessionFactory() as session:
        await _look_in(session, f"{schema_name}, platform")
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_platform_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yield an AsyncSession with search_path set to platform."""
    async with AsyncSessionFactory() as session:
        await _look_in(session, "platform")
        session.sync_session.info["is_platform"] = True
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_session_for_tenant_schema(
    tenant_id: uuid.UUID,
) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for **platform** endpoints that operate on a
    **tenant** schema.

    Takes ``tenant_id`` from the URL path (FastAPI injects path params into
    deps automatically), loads the tenant by UUID, validates the
    ``schema_name``, and yields a session with
    ``SET LOCAL search_path TO <schema>, platform``.

    NOT subscription-gated — platform admins must be able to manage tenant
    users regardless of the tenant's subscription state.

    Raises:
        HTTPException(404): tenant unknown or inactive
        HTTPException(500): schema_name fails defensive validation
            (indicates data corruption)
    """
    # Look up the tenant + validate the schema_name on the same connection
    # the session will use. Using a separate `engine.connect()` here would
    # bind the lookup to the prod engine's pool, which cross-contaminates
    # asyncpg loop state under pytest.
    async with AsyncSessionFactory() as session:
        await session.execute(text("SET LOCAL search_path TO platform"))
        row = (
            await session.execute(
                text(
                    "SELECT schema_name FROM platform.tenants "
                    "WHERE id = :id AND is_active = true"
                ),
                {"id": tenant_id},
            )
        ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Tenant {tenant_id} not found or inactive",
            )

        schema_name: str = row[0]
        if not _SCHEMA_RE.match(schema_name):
            _log.error(
                "Resolved schema_name failed validation — possible data corruption",
                tenant_id=str(tenant_id),
                schema_name=schema_name,
            )
            raise HTTPException(
                status_code=500, detail="Internal configuration error"
            )

        # schema_name validated; safe to interpolate.
        await _look_in(session, f"{schema_name}, platform")
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# What routes and other dependencies use for a session. ``scope="function"`` is
# the point: FastAPI then runs the commit above BEFORE it sends the reply, so a
# save that fails is an error the client sees, and whoever reads the reply finds
# the change saved. With the default scope the reply goes out first. Never write
# ``Depends(get_..._session)`` directly: besides that, one request mixing the two
# scopes would get two separate sessions.
# (tests/core/test_reply_after_save.py checks every route.)
TenantDB = Annotated[AsyncSession, Depends(get_tenant_session, scope="function")]
PlatformDB = Annotated[AsyncSession, Depends(get_platform_session, scope="function")]
TenantSchemaDB = Annotated[
    AsyncSession, Depends(get_session_for_tenant_schema, scope="function")
]
