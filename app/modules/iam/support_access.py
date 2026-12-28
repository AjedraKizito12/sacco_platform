"""What a platform visitor may do inside a SACCO: look, while access lasts.

Called for every request made by an impersonation shadow user, so expiry and
an early end take effect at once instead of when a token runs out.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import text

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def require_live_view_only_access(
    session: AsyncSession, impersonation_id: uuid.UUID, method: str
) -> None:
    """Raises 401 once the access is over, 403 for anything but a read."""
    live = await session.scalar(
        text(
            "SELECT true FROM platform.support_impersonations "
            "WHERE id = :id AND ended_at IS NULL AND revoked_at IS NULL "
            "AND expires_at > now()"
        ),
        {"id": impersonation_id},
    )
    if not live:
        raise HTTPException(status_code=401, detail="Support access has ended")
    if method not in _READ_METHODS:
        raise HTTPException(status_code=403, detail="Support access is view-only")
