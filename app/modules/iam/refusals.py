"""Recording sign-ins and password codes that were refused.

A refusal ends in an ``HTTPException``, and the request's session then drops
everything it holds, so an audit row merely added to it would be lost.
``save_refusal`` saves the row on its own before the caller raises.
"""
from __future__ import annotations

import contextlib
import ipaddress
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import structlog
from fastapi import HTTPException

from app.core.config import get_settings
from app.core.rate_limit.identity import client_ip

if TYPE_CHECKING:
    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

_log = structlog.get_logger(__name__)


class CodeRefused(HTTPException):
    """A password code or link that doesn't work. ``reason`` and ``user_id`` are for
    the audit log only; ``user_id`` is set when the code is genuinely ours."""

    def __init__(self, detail: str, *, reason: str, user_id: object = None) -> None:
        super().__init__(status_code=400, detail=detail)
        self.reason = reason
        self.user_id: uuid.UUID | None = None
        with contextlib.suppress(ValueError):
            self.user_id = uuid.UUID(str(user_id)) if user_id is not None else None


def visitor_ip(request: Request) -> str | None:
    """The visitor's address as the rate limiter sees it, or None if it isn't one."""
    raw = client_ip(request, trusted_proxy=get_settings().rate_limit_trusted_proxy)
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def mask_email(email: str) -> str:
    """``jane@example.com`` → ``j***@example.com``: enough to spot a pattern, without
    keeping the address of someone who has no account here."""
    name, _, domain = email.rpartition("@")
    return f"{name[:1]}***@{domain}"


async def save_refusal(
    db: AsyncSession, write: Callable[..., Awaitable[None]], **entry: Any
) -> None:
    """Save one audit entry now, whatever the caller raises next.

    Whatever else the request had changed is dropped first: a refused request must
    leave nothing behind but this entry. Objects loaded earlier can't be read after
    this. Never raises: a refusal stays the same refusal if the log can't be written.
    """
    try:
        await db.rollback()
        await write(db=db, **entry)
        await db.commit()
    except Exception as exc:  # noqa: BLE001 — see above
        _log.error(
            "iam.refusal_not_recorded",
            operation=entry.get("operation"),
            error=type(exc).__name__,
        )
        with contextlib.suppress(Exception):
            await db.rollback()
