from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.modules.exports.service import ExportStateError, MemberExportService

TEST_TENANT_SCHEMA = "tenant_test"

# Session pattern mirrors tests/modules/credit/test_guarantor_service.py: the
# service commits its own transactions, so we use a body-created session (NOT an
# async fixture holding a connection across yield — that trips asyncpg's
# "attached to a different loop") with an after_begin listener re-applying
# search_path after every commit. Cleanup is scoped to export markers.


def _factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def _new_session(engine: AsyncEngine) -> AsyncSession:
    session = _factory(engine)()

    @sa_event.listens_for(session.sync_session, "after_begin")
    def _reapply_search_path(sess, transaction, connection):  # type: ignore[misc]  # noqa: ANN001,ANN202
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


async def _make_member(session: AsyncSession) -> uuid.UUID:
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
async def test_request_is_idempotent(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
        key = "k-" + uuid.uuid4().hex
        a = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=key,
        )
        b = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=key,
        )
        assert a.id == b.id
    finally:
        await session.close()
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_process_one_sets_ready_with_bytes(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
        exp = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=uuid.uuid4().hex,
        )
        out = await svc.process_one(exp.id)
        assert out.status == "ready"
        assert out.file_bytes is not None
        assert out.checksum
        assert out.available_until is not None
        assert out.available_until > datetime.now(UTC)
        assert out.file_name == "full_record.csv"
    finally:
        await session.close()
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_process_one_publishes_ready_notification(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
        exp = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="pdf", from_date=None, to_date=None,
            idempotency_key=uuid.uuid4().hex,
        )
        await svc.process_one(exp.id)
        count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM notification_events "
                    "WHERE event_code = 'member_export_ready' AND recipient_user_id = :m"
                ),
                {"m": member_id},
            )
        ).scalar_one()
        assert count == 1
    finally:
        await session.close()
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_cancel_only_when_queued(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
        exp = await svc.request(
            member_id=member_id, requested_by_type="member", requested_by_id=member_id,
            export_type="full_record", format="csv", from_date=None, to_date=None,
            idempotency_key=uuid.uuid4().hex,
        )
        await svc.cancel(exp.id)
        got = await svc.get(exp.id)
        assert got is not None
        assert got.status == "cancelled"
        # process_one on a non-queued row is a no-op, not an error.
        await svc.process_one(exp.id)
        with pytest.raises(ExportStateError):
            await svc.cancel(exp.id)
    finally:
        await session.close()
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_expire_due_nulls_bytes(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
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
        n = await svc.expire_due()
        assert n == 1
        after = await svc.get(exp.id)
        assert after is not None
        assert after.status == "expired"
        assert after.file_bytes is None
    finally:
        await session.close()
        await _cleanup(test_engine)


@pytest.mark.anyio
async def test_request_snapshots_date_filters(test_engine: AsyncEngine) -> None:
    session = await _new_session(test_engine)
    try:
        svc = MemberExportService(session)
        member_id = await _make_member(session)
        exp = await svc.request(
            member_id=member_id, requested_by_type="tenant_user",
            requested_by_id=uuid.uuid4(), export_type="savings_statement", format="xlsx",
            from_date=date(2026, 1, 1), to_date=date(2026, 3, 31),
            idempotency_key=uuid.uuid4().hex,
        )
        assert exp.filters == {"from_date": "2026-01-01", "to_date": "2026-03-31"}
    finally:
        await session.close()
        await _cleanup(test_engine)
