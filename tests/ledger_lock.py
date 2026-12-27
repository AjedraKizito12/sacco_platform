"""Test-only escape hatch from the ledger append-only lock.

``app.modules.ledger.append_only`` installs triggers that reject UPDATE,
DELETE and TRUNCATE on the money tables. Tests that commit fixture rows still
need to delete them afterwards; this lets that one cleanup transaction past the
triggers. Never import it from ``app/`` — production has no bypass, and
``tests/modules/ledger/test_append_only.py`` fails if app code uses the switch.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def allow_ledger_cleanup(session: AsyncSession) -> None:
    """Disable triggers until the session's current transaction ends.

    ``SET LOCAL`` scopes it to this transaction: it lapses on commit or
    rollback. Requires a superuser connection (the test database role is one).
    """
    await session.execute(text("SET LOCAL session_replication_role = replica"))
