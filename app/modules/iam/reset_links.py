"""Password links for email (the one sanctioned token-in-a-message path).

Three notices carry one: ``password_reset`` (the person asked, 15 minutes),
``staff_set_password`` (an admin added them or asked for a reset, 24 hours) and
``member_set_password`` (staff set up a member's portal access, 24 hours).
Nobody but the recipient ever sees the link, including whoever triggered it.

The token is created at the moment of sending and only its SHA-256 is kept, in
Redis, under one key per person with the link's TTL. One key per person is
what makes a retry or a newer request invalidate every earlier link. The token
travels in the URL fragment, so browsers never send it to a server or put it in
a Referer header.

Codes staff issue to MEMBERS (24h, shown once in the portal) are separate: they keep
the per-JTI key described in reset_tokens.py, plus a pointer per member so that
a newer code, or the member using their emailed link, ends the earlier code.
"""
from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import Select, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.notifications import send_time
from app.core.notifications.models import PlatformNotificationEvent, TenantNotificationEvent
from app.core.notifications.send_time import SendTimeContextError
from app.modules.iam.refusals import CodeRefused
from app.modules.iam.reset_tokens import LINK_TOKEN_TYPE, make_reset_token
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.members.models import Member
from app.platform_.models import PlatformUser

LINK_TTL_SECONDS = 900
# Someone else started this one, so the person may not be at their inbox.
STAFF_LINK_TTL_SECONDS = 24 * 60 * 60
_TTL = {
    "password_reset": LINK_TTL_SECONDS,
    "staff_set_password": STAFF_LINK_TTL_SECONDS,
    "member_set_password": STAFF_LINK_TTL_SECONDS,
}
# Whose notice carries the link when someone else triggers it.
_SET_PASSWORD_CODE = {"tenant_user": "staff_set_password", "member": "member_set_password"}
# A request older than this gets no link, even if an operator resends it.
_MAX_REQUEST_AGE = timedelta(hours=1)
# Per account, on top of the per-IP limit, so nobody can flood an inbox.
_MAX_REQUESTS_PER_HOUR = 5

_PATHS = {
    "platform_user": "/platform/reset-password",
    "tenant_user": "/reset-password",
    "member": "/member/reset-password",
}
_CONSUME_LUA = (
    "if redis.call('GET', KEYS[1]) == ARGV[1] then "
    "return redis.call('DEL', KEYS[1]) else return 0 end"
)
_USED = "Reset token has already been used or has expired"


def _key(kind: str, user_id: object) -> str:
    return f"iam:pwreset:link:{kind}:{user_id}"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── Request ───────────────────────────────────────────────────────────────────


async def publish_reset_notice(
    db: AsyncSession, *, kind: str, user_id: uuid.UUID, email: str | None
) -> None:
    """Queue the self-service reset email. No token exists yet at this point.

    Over the per-account cap this silently does nothing, so the caller's
    response stays identical (anti-enumeration).
    """
    from app.core.notifications.service import NotificationService  # noqa: PLC0415

    platform = kind == "platform_user"
    model: Any = PlatformNotificationEvent if platform else TenantNotificationEvent
    recent = await db.scalar(
        select(func.count()).select_from(model).where(
            model.event_code == "password_reset",
            model.recipient_kind == kind,
            model.recipient_user_id == user_id,
            model.created_at > func.now() - timedelta(hours=1),
        )
    )
    if (recent or 0) >= _MAX_REQUESTS_PER_HOUR:
        return
    await NotificationService(db, platform=platform).publish(
        event_code="password_reset",
        recipient_kind=kind,
        recipient_user_id=user_id,
        recipient_email=email,
        context={},
    )


async def queue_password_link(
    db: AsyncSession, *, user_id: uuid.UUID, email: str, kind: str = "tenant_user"
) -> None:
    """Queue the email that lets a staff member or member choose their password."""
    from app.core.notifications.service import NotificationService  # noqa: PLC0415

    await NotificationService(db, platform=False).publish(
        event_code=_SET_PASSWORD_CODE[kind],
        recipient_kind=kind,
        recipient_user_id=user_id,
        recipient_email=email,
        context={},
    )


def password_email_on(kind: str = "tenant_user") -> bool:
    """False when this system is set up to send no such email, so the portal
    can say so instead of promising one."""
    from app.core.notifications.providers import get_email_provider  # noqa: PLC0415

    return (
        get_email_provider().delivers
        and _SET_PASSWORD_CODE[kind] in get_settings().notify_email_event_codes
    )


# ── Send ──────────────────────────────────────────────────────────────────────


async def _current_email(session: AsyncSession, kind: str, user_id: uuid.UUID) -> str | None:
    """The account's address if it may reset its password right now, else None."""
    query: Select[tuple[str]] | Select[tuple[str | None]]
    if kind == "platform_user":
        query = select(PlatformUser.email).where(
            PlatformUser.id == user_id, PlatformUser.is_active.is_(True)
        )
    elif kind == "tenant_user":
        # Impersonation shadows are SACCO admins without a password: giving one
        # a password would bypass the impersonation approval.
        query = select(TenantUser.email).where(
            TenantUser.id == user_id,
            TenantUser.is_active.is_(True),
            TenantUser.impersonation_id.is_(None),
        )
    else:
        # Locked until the link is stored: a change of address waits, then ends it.
        query = (
            select(Member.email)
            .where(Member.id == user_id, Member.portal_enabled.is_(True))
            .with_for_update(read=True)
        )
    email: str | None = await session.scalar(query)
    return email


async def build_reset_link(session: AsyncSession, event: Any) -> dict[str, str]:
    """Send-time builder: mint a fresh token, store its hash, return the link."""
    import redis.asyncio as aioredis  # noqa: PLC0415

    settings = get_settings()
    if event.created_at < datetime.now(UTC) - _MAX_REQUEST_AGE:
        raise SendTimeContextError("reset request is too old")
    kind, user_id = event.recipient_kind, event.recipient_user_id
    email = await _current_email(session, kind, user_id)
    if not email or email != event.recipient_email:
        raise SendTimeContextError("account can't reset or its address changed")

    query = ""
    if kind != "platform_user":
        slug = await session.scalar(
            text("SELECT slug FROM platform.tenants WHERE schema_name = current_schema()")
        )
        if not slug:
            raise SendTimeContextError("tenant not found")
        query = f"?tenant={slug}"
    extra = (
        await _new_password_context(session, kind, user_id)
        if event.event_code in _SET_PASSWORD_CODE.values()
        else {}
    )

    ttl = _TTL[event.event_code]
    token, _ = make_reset_token(
        str(user_id), settings.app_secret_key, ttl=ttl, token_type=LINK_TOKEN_TYPE
    )
    client = aioredis.from_url(settings.redis_url)  # type: ignore[no-untyped-call]
    try:
        await client.set(_key(kind, user_id), _digest(token), ex=ttl)
    finally:
        await client.aclose()
    return {
        **extra,
        "reset_url": f"{settings.portal_base_url}{_PATHS[kind]}{query}#token={token}",
    }


async def _new_password_context(
    session: AsyncSession, kind: str, user_id: uuid.UUID
) -> dict[str, str]:
    """Wording for the email: which SACCO, and a new account or a reset."""
    model: Any = TenantUser if kind == "tenant_user" else Member
    name = await session.scalar(
        text("SELECT name FROM platform.tenants WHERE schema_name = current_schema()")
    )
    has_password = await session.scalar(
        select(model.hashed_password.is_not(None)).where(model.id == user_id)
    )
    return {"sacco_name": str(name), "new_account": "" if has_password else "yes"}


for _code in _TTL:
    send_time.register(_code, build_reset_link)


# ── Codes shown to staff (members only) ───────────────────────────────────────


def _code_key(kind: str, user_id: object) -> str:
    return f"iam:pwreset:code:{kind}:{user_id}"


async def remember_code(redis: Any, *, kind: str, user_id: uuid.UUID, jti: str, ttl: int) -> None:
    """Make this the person's only working code."""
    await _drop_code(redis, kind=kind, user_id=user_id)
    await redis.set(f"iam:pwreset:{jti}", "1", ex=ttl)
    await redis.set(_code_key(kind, user_id), jti, ex=ttl)


async def _drop_code(redis: Any, *, kind: str, user_id: object) -> None:
    jti = await redis.getdel(_code_key(kind, user_id))
    if jti:
        await redis.delete(f"iam:pwreset:{jti.decode() if isinstance(jti, bytes) else jti}")


async def end_all(*, kind: str, user_id: uuid.UUID) -> None:
    """End every link and code this person has not used yet.

    Raises when Redis is unavailable: the caller must not go on as if they had ended.
    """
    import redis.asyncio as aioredis  # noqa: PLC0415

    client = aioredis.from_url(get_settings().redis_url)  # type: ignore[no-untyped-call]
    try:
        await client.delete(_key(kind, user_id))
        await _drop_code(client, kind=kind, user_id=user_id)
    finally:
        await client.aclose()


# ── Confirm ───────────────────────────────────────────────────────────────────


async def require_unused(
    redis: Any | None, *, kind: str, token: str, payload: dict[str, str | int]
) -> None:
    """400 unless the (already signature-checked) token is still outstanding."""
    if payload["type"] == LINK_TOKEN_TYPE:
        if redis is None:  # single use can't be enforced: refuse, don't degrade
            raise HTTPException(status_code=503, detail="Password reset is unavailable")
        stored = await redis.get(_key(kind, payload["sub"]))
        if isinstance(stored, bytes):
            stored = stored.decode()
        if not isinstance(stored, str) or not hmac.compare_digest(stored, _digest(token)):
            raise CodeRefused(_USED, reason="used_code", user_id=payload["sub"])
    elif redis is not None and not await redis.exists(f"iam:pwreset:{payload['jti']}"):
        raise CodeRefused(_USED, reason="used_code", user_id=payload["sub"])


async def consume(
    redis: Any | None, *, kind: str, token: str, payload: dict[str, str | int]
) -> None:
    """Burn the token atomically: of two simultaneous uses, one gets a 400."""
    if redis is None:
        return
    key = _key(kind, payload["sub"])
    if payload["type"] == LINK_TOKEN_TYPE:
        burned = cast("int", await redis.eval(_CONSUME_LUA, 1, key, _digest(token)))
    else:
        burned = await redis.delete(f"iam:pwreset:{payload['jti']}")
        await redis.delete(key)  # the password changed: drop any emailed link too
    if not burned:
        raise CodeRefused(_USED, reason="used_code", user_id=payload["sub"])
    # The person has their password: a code staff saw must not change it.
    await _drop_code(redis, kind=kind, user_id=payload["sub"])
