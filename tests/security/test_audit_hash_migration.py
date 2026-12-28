"""Platform 020 and tenant 025 remove stored hashes and nothing else."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

ROOT = Path(__file__).parents[2] / "alembic"


@pytest.mark.parametrize(
    ("path", "schema"),
    [
        ("tenant/versions/025_audit_drop_password_hashes.py", "tenant_test"),
        ("platform/versions/020_audit_drop_password_hashes.py", "platform"),
    ],
)
# The app stores a missing "before" as JSON null, which is not SQL NULL.
@pytest.mark.parametrize("missing", ["NULL", "'null'::jsonb"])
async def test_only_the_hash_is_removed(
    test_engine: AsyncEngine, path: str, schema: str, missing: str
) -> None:
    spec = importlib.util.spec_from_file_location("hash_migration", ROOT / path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with patch.object(migration, "op") as op:
        migration.upgrade()
    statements = [call.args[0] for call in op.execute.call_args_list]

    async with test_engine.connect() as conn:  # rolled back on exit
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        select = "SELECT before_state::text, after_state FROM audit_log WHERE table_name='migtest'"
        await conn.execute(
            text(
                "INSERT INTO audit_log (id, table_name, record_id, operation, actor_type, "  # noqa: S608
                "before_state, after_state, occurred_at) VALUES "
                "(gen_random_uuid(), 'migtest', gen_random_uuid(), 'update', 'system', "
                f"{missing}, '{{\"hashed_password\": \"x\", \"full_name\": \"Kept\"}}', now())"
            )
        )
        before = (await conn.execute(text(select))).one()
        for statement in statements:
            await conn.execute(text(statement))
        after = (await conn.execute(text(select))).one()
        assert after == (before[0], {"full_name": "Kept"})
