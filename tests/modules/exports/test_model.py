from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.modules.exports.models import MemberExport

SCHEMA = "tenant_test"


def test_member_export_no_schema_in_table_args() -> None:
    # Tenant table: no schema in __table_args__ (resolved via search_path).
    table_args = MemberExport.__table_args__
    last = table_args[-1] if isinstance(table_args, tuple) else table_args
    assert "schema" not in last
    assert MemberExport.__tablename__ == "member_exports"


async def test_member_export_defaults(test_engine: AsyncEngine) -> None:
    # NOTE: uses async_sessionmaker + commit + cleanup, not the
    # tenant_session fixture — flush() on a session bound to a shared
    # connection breaks (see project memory: "Test patterns for IAM
    # models"). Commit-based sessions are the safe pattern for model tests.
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    export_id = uuid.uuid4()
    try:
        async with factory() as s:
            await s.execute(text(f"SET search_path TO {SCHEMA}, platform"))
            s.add(
                MemberExport(
                    id=export_id,
                    member_id=uuid.uuid4(),
                    requested_by_type="member",
                    requested_by_id=uuid.uuid4(),
                    export_type="full_record",
                    format="pdf",
                    filters={},
                    idempotency_key="k-" + uuid.uuid4().hex,
                )
            )
            await s.commit()

        async with factory() as s:
            await s.execute(text(f"SET search_path TO {SCHEMA}, platform"))
            row = await s.get(MemberExport, export_id)
            assert row is not None
            assert row.status == "queued"
            assert row.file_bytes is None
            assert row.created_at is not None
    finally:
        async with factory() as s:
            await s.execute(text(f"SET search_path TO {SCHEMA}, platform"))
            await s.execute(text("DELETE FROM member_exports WHERE id = :id"), {"id": export_id})
            await s.commit()
