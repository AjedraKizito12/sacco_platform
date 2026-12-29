"""Template values that exist only while an email is being sent.

Some values must never be stored: a password reset link is a credential. The
owning module registers a builder here; the dispatcher calls it immediately
before a real send and drops the result. It is never written to the event, the
delivery row or a log line. Codes in REQUIRED fail closed when no builder is
registered, rather than sending an email with a hole in it.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

Builder = Callable[[AsyncSession, Any], Awaitable[dict[str, str]]]

REQUIRED: frozenset[str] = frozenset(
    {"password_reset", "staff_set_password", "member_set_password"}
)
_BUILDERS: dict[str, Builder] = {}


class SendTimeContextError(Exception):
    """The value can't be built. The message is stored, so keep it secret-free."""


def register(event_code: str, builder: Builder) -> None:
    _BUILDERS[event_code] = builder


async def build(session: AsyncSession, event: Any) -> dict[str, str]:
    if event.event_code not in REQUIRED:
        return {}
    builder = _BUILDERS.get(event.event_code)
    if builder is None:
        raise SendTimeContextError("no send-time builder registered")
    return await builder(session, event)
