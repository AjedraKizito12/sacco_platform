import asyncio
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from typing import Any

import aio_pika
import logfire
import structlog
from elasticsearch import AsyncElasticsearch
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.db import READ_METHODS, engine
from app.core.idempotency import IdempotencyConflict
from app.core.notifications.api import (
    member_self_router as notifications_member_router,
)
from app.core.notifications.api import (
    platform_admin_router as notifications_platform_admin_router,
)
from app.core.notifications.api import (
    platform_self_router as notifications_platform_self_router,
)
from app.core.notifications.api import (
    tenant_self_router as notifications_tenant_router,
)
from app.core.observability.logging import scrub_event_dict
from app.core.rate_limit import RateLimitMiddleware
from app.core.search.api import (
    platform_search_router,
    tenant_search_router,
)
from app.core.security.headers import SecurityHeadersMiddleware
from app.modules.credit import executors as _credit_executors  # noqa: F401
from app.modules.credit.api import member_app_router as credit_member_app_router
from app.modules.credit.api import member_products_router as credit_member_products_router
from app.modules.credit.api import member_router as credit_member_router
from app.modules.credit.api import router as credit_router
from app.modules.dashboard.api import router as dashboard_router
from app.modules.exports.api import member_router as exports_member_router
from app.modules.exports.api import router as exports_router
from app.modules.fees import executors as _fees_executors  # noqa: F401
from app.modules.fees.api import member_router as fees_member_router
from app.modules.fees.api import router as fees_router
from app.modules.iam.keys.api import jwks_router, key_mgmt_router
from app.modules.iam.member_auth.api import router as member_auth_router
from app.modules.iam.permissions import PermissionDenied
from app.modules.iam.platform_auth.api import router as platform_auth_router
from app.modules.iam.roles.api import router as staff_roles_router
from app.modules.iam.tenant_auth.api import router as tenant_auth_router
from app.modules.iam.tenant_users.staff_api import router as staff_router
from app.modules.ledger import executors as _ledger_executors  # noqa: F401
from app.modules.ledger.api import router as ledger_router
from app.modules.maker_checker.api import router as maker_checker_router
from app.modules.maker_checker.platform_api import router as platform_maker_checker_router
from app.modules.members import executors as _members_executors  # noqa: F401
from app.modules.members.api import member_router as members_self_router
from app.modules.members.api import router as members_router
from app.modules.organization.api import router as organization_router
from app.modules.reporting.api import member_router as reporting_member_router
from app.modules.reporting.api import router as reporting_router
from app.modules.reversals import executors as _reversals_executors  # noqa: F401
from app.modules.reversals.api import router as reversals_router
from app.modules.savings import executors as _savings_executors  # noqa: F401
from app.modules.savings.api import member_router as savings_member_router
from app.modules.savings.api import router as savings_router
from app.modules.shares import executors as _shares_executors  # noqa: F401
from app.modules.shares.api import member_router as shares_member_router
from app.modules.shares.api import router as shares_router
from app.platform_.admin.api import router as platform_admin_router
from app.platform_.audit.api import router as platform_audit_router
from app.platform_.audit.api import tenant_router as tenant_audit_router
from app.platform_.auth import get_current_superuser
from app.platform_.billing import executors as _billing_executors  # noqa: F401
from app.platform_.billing.api import (
    platform_router as billing_platform_router,
)
from app.platform_.billing.api import (
    tenant_router as billing_tenant_router,
)
from app.platform_.impersonations.api import router as impersonations_router
from app.platform_.impersonations.sacco_api import router as support_access_router
from app.platform_.kyc.api import router as platform_kyc_router
from app.platform_.ops.api import router as ops_router
from app.platform_.rate_limits.api import router as rate_limits_router
from app.platform_.security.api import router as security_router
from app.platform_.tenant_users_admin.api import (
    router as tenant_users_admin_router,
)
from app.platform_.tenants import executors as _tenants_executors  # noqa: F401
from app.platform_.tenants.api import router as platform_tenants_router
from app.platform_.users.api import router as platform_users_router

settings = get_settings()


def _configure_logging() -> None:
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.ExceptionRenderer(),
    ]
    # Scrub PII/secrets before the record is rendered AND before the Logfire
    # processor (next) sees the dict -- scrubbed keys must never ship as
    # Logfire log record attributes.
    processors.append(scrub_event_dict)
    processors.append(logfire.StructlogProcessor())
    if settings.structlog_json:
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            structlog.stdlib.NAME_TO_LEVEL[settings.log_level.lower()]  # type: ignore[attr-defined]
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


_configure_logging()
_log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> Any:
    from app.core.observability import configure_observability
    configure_observability(service="api", app=app)

    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=False)

    # Refuse stub auth in production.
    if settings.app_env == "production" and settings.platform_auth_mode == "stub":
        raise RuntimeError(
            "Refusing to boot: PLATFORM_AUTH_MODE=stub is forbidden in production. "
            "Set PLATFORM_AUTH_MODE=jwt when IAM ships."
        )
    if settings.app_env == "production" and settings.tenant_auth_mode == "stub":
        raise RuntimeError(
            "Refusing to boot: TENANT_AUTH_MODE=stub is forbidden in production. "
            "Set TENANT_AUTH_MODE=jwt when IAM ships."
        )
    if settings.app_env == "production" and settings.member_auth_mode == "stub":
        raise RuntimeError(
            "Refusing to boot: MEMBER_AUTH_MODE=stub is forbidden in production. "
            "Set MEMBER_AUTH_MODE=jwt for the member self-service portal."
        )

    # Verify active signing keys exist when JWT auth is enabled.
    if settings.platform_auth_mode == "jwt" or settings.tenant_auth_mode == "jwt":
        from app.modules.iam.keys.service import verify_boot_keys
        await verify_boot_keys()

    _log.info("Startup complete", env=settings.app_env)
    yield
    await app.state.redis.aclose()
    await engine.dispose()
    _log.info("Shutdown complete")


app: FastAPI = FastAPI(
    title="SACCO Platform API",
    lifespan=lifespan,
    docs_url=None if settings.app_env == "production" else "/docs",
    redoc_url=None if settings.app_env == "production" else "/redoc",
    openapi_url=None if settings.app_env == "production" else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registered after CORS but before the request_id decorator below. Starlette
# builds the middleware stack in REVERSE registration order (last-registered
# = outermost), so this arrangement puts request_id outermost (its
# contextvar is bound — and its X-Request-ID header applied on the way out —
# around every other middleware, including a 429 short-circuit from here),
# RateLimitMiddleware just inside it (runs before routing/auth deps), and
# CORS innermost of the three.
app.add_middleware(RateLimitMiddleware)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next: Any) -> Any:
    request_id = request.headers.get(settings.request_id_header) or str(uuid.uuid4())
    structlog.contextvars.bind_contextvars(request_id=request_id)
    response = await call_next(request)
    response.headers[settings.request_id_header] = request_id
    structlog.contextvars.clear_contextvars()
    return response


# Registered after request_id_middleware. Starlette builds the middleware stack
# in REVERSE registration order (last-registered = outermost), so this
# arrangement puts SecurityHeadersMiddleware outermost — its headers are applied
# around every other middleware and all responses, including error responses.
app.add_middleware(SecurityHeadersMiddleware)


app.include_router(maker_checker_router)
app.include_router(platform_maker_checker_router)
app.include_router(ledger_router)
app.include_router(members_router)
app.include_router(members_self_router)
app.include_router(organization_router)
app.include_router(shares_router)
app.include_router(shares_member_router)
app.include_router(savings_router)
app.include_router(savings_member_router)
app.include_router(credit_router)
app.include_router(credit_member_router)
app.include_router(credit_member_app_router)
app.include_router(credit_member_products_router)
app.include_router(fees_router)
app.include_router(fees_member_router)
app.include_router(reversals_router)
app.include_router(reporting_router)
app.include_router(reporting_member_router)
app.include_router(exports_router)
app.include_router(exports_member_router)
app.include_router(dashboard_router)
app.include_router(notifications_platform_self_router)
app.include_router(notifications_tenant_router)
app.include_router(notifications_member_router)
app.include_router(notifications_platform_admin_router)
app.include_router(platform_auth_router)
app.include_router(tenant_auth_router)
app.include_router(staff_router)
app.include_router(staff_roles_router)
app.include_router(member_auth_router)
app.include_router(billing_platform_router)
app.include_router(billing_tenant_router)
app.include_router(platform_tenants_router)
app.include_router(platform_users_router)
app.include_router(impersonations_router)
app.include_router(support_access_router)
app.include_router(platform_kyc_router)
app.include_router(tenant_users_admin_router)
app.include_router(platform_admin_router)
app.include_router(ops_router)
app.include_router(security_router)
app.include_router(rate_limits_router)
app.include_router(platform_audit_router)
app.include_router(tenant_audit_router)
app.include_router(platform_search_router)
app.include_router(tenant_search_router)
app.include_router(jwks_router)
app.include_router(
    key_mgmt_router,
    dependencies=[Depends(get_current_superuser)],
)


@app.exception_handler(IdempotencyConflict)
async def idempotency_conflict_handler(
    _request: Request, exc: IdempotencyConflict
) -> JSONResponse:
    # `code` lets the portal tell this apart from other 409s.
    return JSONResponse(status_code=409, content={"detail": str(exc), "code": exc.code})


@app.exception_handler(PermissionDenied)
async def permission_denied_handler(_request: Request, exc: PermissionDenied) -> JSONResponse:
    # `code` tells the portal this is about the person's roles, not the subscription.
    return JSONResponse(status_code=403, content={"detail": str(exc), "code": exc.code})


@app.exception_handler(SQLAlchemyError)
async def database_error_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    """Mostly a save that failed. If the connection dropped during the save it may
    still have gone through, so the message asks people to look before retrying."""
    # The error's own text can hold the values being saved: log only its kind and place.
    _log.error(
        "Database error",
        path=request.url.path,
        error=type(getattr(exc, "orig", None) or exc).__name__,
        where=traceback.format_tb(exc.__traceback__),
    )
    if request.method in READ_METHODS:
        return JSONResponse(status_code=500, content={"detail": "internal server error"})
    return JSONResponse(
        status_code=500,
        content={
            "detail": "We couldn't confirm that this was saved. "
            "Reload the page to check before trying again.",
            "code": "save_unconfirmed",
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    _log.exception("Unhandled exception", path=request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "internal server error"},
    )


# ── Health endpoints ──────────────────────────────────────────────────────────


@app.get("/healthz", tags=["ops"])
async def healthz() -> dict[str, str]:
    """Liveness probe — returns 200 immediately without touching dependencies."""
    return {"status": "ok"}


async def _check_postgres() -> dict[str, object]:
    from sqlalchemy import text

    start = time.perf_counter()
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        status = "ok"
    except Exception as exc:
        status = f"error: {exc}"
    return {"status": status, "latency_ms": round((time.perf_counter() - start) * 1000, 1)}


async def _check_redis(redis_client: Redis) -> dict[str, object]:
    start = time.perf_counter()
    try:
        await redis_client.ping()
        status = "ok"
    except Exception as exc:
        status = f"error: {exc}"
    return {"status": status, "latency_ms": round((time.perf_counter() - start) * 1000, 1)}


async def _check_rabbitmq() -> dict[str, object]:
    start = time.perf_counter()
    try:
        conn = await asyncio.wait_for(
            aio_pika.connect_robust(settings.rabbitmq_url),
            timeout=3.0,
        )
        await conn.close()
        status = "ok"
    except Exception as exc:
        status = f"error: {exc}"
    return {"status": status, "latency_ms": round((time.perf_counter() - start) * 1000, 1)}


async def _check_elasticsearch() -> dict[str, object]:
    start = time.perf_counter()
    es = AsyncElasticsearch(settings.elasticsearch_url)
    try:
        await asyncio.wait_for(es.cluster.health(), timeout=3.0)
        status = "ok"
    except Exception as exc:
        status = f"error: {exc}"
    finally:
        await es.close()
    return {"status": status, "latency_ms": round((time.perf_counter() - start) * 1000, 1)}


@app.get("/readyz", tags=["ops"])
async def readyz(request: Request) -> JSONResponse:
    """Readiness probe — checks all four infra dependencies concurrently."""
    postgres, redis, rabbitmq, elasticsearch = await asyncio.gather(
        _check_postgres(),
        _check_redis(request.app.state.redis),
        _check_rabbitmq(),
        _check_elasticsearch(),
    )
    checks = {
        "postgres": postgres,
        "redis": redis,
        "rabbitmq": rabbitmq,
        "elasticsearch": elasticsearch,
    }
    all_ok = all(check["status"] == "ok" for check in checks.values())
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"status": "ok" if all_ok else "degraded", "checks": checks},
    )
