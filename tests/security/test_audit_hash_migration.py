"""Tenant migration 025 removes stored hashes and nothing else."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

ROOT = Path(__file__).parents[2] / "alembic"


async def test_only_the_hash_is_removed(test_engine: AsyncEngine) -> None:
    path = ROOT / "tenant/versions/025_audit_drop_password_hashes.py"
    spec = importlib.util.spec_from_file_location("m025", path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with patch.object(migration, "op") as op:
        migration.upgrade()
    statement = op.execute.call_args.args[0]

    async with test_engine.connect() as conn:  # rolled back on exit
        await conn.execute(text("SET LOCAL search_path TO tenant_test, platform"))
        await conn.execute(
            text(
                "INSERT INTO audit_log (id, table_name, record_id, operation, actor_type, "
                "before_state, after_state, occurred_at) VALUES "
                "(gen_random_uuid(), 'mig025', gen_random_uuid(), 'update', 'system', "
                "NULL, '{\"hashed_password\": \"x\", \"full_name\": \"Kept\"}', now())"
            )
        )
        await conn.execute(text(statement))
        row = (
            await conn.execute(
                text("SELECT before_state, after_state FROM audit_log WHERE table_name='mig025'")
            )
        ).one()
        assert row == (None, {"full_name": "Kept"})
