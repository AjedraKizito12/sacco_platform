from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.modules.exports.beat import _expire_for_schema, _process_for_schema
from app.modules.exports.service import MemberExportService

TEST_TENANT_SCHEMA = "tenant_test"


def _factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _new_session(engine: AsyncEngine) -> AsyncSession:
    session = _factory(engine)()

    @sa_event.listens_for(session.sync_session, "after_begin")
    def _reapply(sess, transaction, connection):  # type: ignore[misc]  # noqa: ANN001,ANN202
        connection.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))

    await session.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))
    return session


async def _cleanup(engine: AsyncEngine) -> None:
    async with _factory(engine)() as session:
        await session.execute(text(f"SET search_path TO {TEST_TENANT_SCHEMA}, platform"))
        await session.execute(
            text("DELETE FROM notification_deliveries WHERE notification_event_id IN "
                 "(SELECT id FROM notification_events WHERE event_code LIKE 'member_export%')")
        )
        await session.execute(
            text("DELETE FROM notification_events WHERE event_code LIKE 'member_export%'")
        )
        await session.execute(text("DELETE FROM member_exports"))
        await session.execute(text("DELETE FROM audit_log WHERE table_name = 'member_exports'"))
        await session.execute(text("DELETE FROM members WHERE member_number LIKE 'EXPTEST-%'"))
        await session.commit()


async def _seed_member(session: AsyncSession) -> uuid.UUID:
    member_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO members "
            "(id, member_number, full_name, date_of_birth, gender, email, status, "
            " created_at, updated_at) "
            "VALUES (:id, :num, 'Ada Byte', '1990-01-01', 'female', "
            "'ada@example.com', 'active', now(), now())"
        ),
        {"id": member_id, "num": f"EXPTEST-{member_id.hex[:8]}"},
    )
    await session.commit()
    return member_id


@pytest.mark.anyio
async def test_process_for_schema_claims_queued(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        member_id = await _seed_member(session)
        exp = await MemberExportService(session).request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=uuid.uuid4().hex,
        )
        export_id = exp.id
    finally:
        await session.close()

    try:
        n = await _process_for_schema(test_engine, TEST_TENANT_SCHEMA)
        assert n == 1

        check = await _new_session(test_engine)
        try:
            status = (
                await check.execute(
                    text("SELECT status FROM member_exports WHERE id = :id"),
                    {"id": export_id},
                )
            ).scalar_one()
            assert status == "ready"
        finally:
            await check.close()
    finally:
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_expire_for_schema_expires_past_retention(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        member_id = await _seed_member(session)
        svc = MemberExportService(session)
        exp = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=uuid.uuid4().hex,
        )
        await svc.process_one(exp.id)
        row = await svc.get(exp.id)
        assert row is not None
        row.available_until = datetime.now(UTC) - timedelta(days=1)
        await session.commit()
        export_id = exp.id
    finally:
        await session.close()

    try:
        n = await _expire_for_schema(test_engine, TEST_TENANT_SCHEMA)
        assert n == 1

        check = await _new_session(test_engine)
        try:
            row = (
                await check.execute(
                    text("SELECT status, file_bytes FROM member_exports WHERE id = :id"),
                    {"id": export_id},
                )
            ).one()
            assert row[0] == "expired"
            assert row[1] is None
        finally:
            await check.close()
    finally:
        await _cleanup(test_engine)
