"""Scheduled fees charge nobody until an admin confirms a start date."""
from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from alembic import command
from app.modules.fees import beat
from app.modules.fees.models import FeeType
from app.modules.fees.service import (
    FeeAssessmentService,
    FeeChargingNotAllowed,
    ScheduledFeeService,
)
from app.platform_.provisioning.migrations import run_tenant_migrations
from tests.modules.fees.test_default_fee_accounts import (
    CONFIRM_ANNUAL_FEE,
    _config,
    _rows,
    _run,
    seeded_schema,  # noqa: F401 (fixture)
)
from tests.security.conftest import (
    TEST_TENANT_SCHEMA,
    Seeded,
    _client,
    _seed_tenant_user,
    operator_headers,
    tenant_db_override,
)

_ADD_MEMBERS = (
    "INSERT INTO members (id, member_number, full_name, date_of_birth, gender, status) VALUES "
    "(gen_random_uuid(), 'M-1', 'Active One', '1990-01-01', 'female', 'active'), "
    "(gen_random_uuid(), 'M-2', 'Active Two', '1990-01-01', 'male', 'active'), "
    "(gen_random_uuid(), 'M-3', 'Not Active', '1990-01-01', 'male', 'pending')"
)


@pytest.fixture
async def schema(test_engine: AsyncEngine, seeded_schema: str) -> str:  # noqa: F811
    await _run(test_engine, seeded_schema, _ADD_MEMBERS)
    return seeded_schema


@asynccontextmanager
async def _open(engine: AsyncEngine, schema: str) -> AsyncGenerator[AsyncSession, None]:
    """A session on the tenant's schema, committed at the end."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        await s.execute(text(f"SET LOCAL search_path TO {schema}, platform"))
        yield s
        await s.commit()


async def _annual_fee(session: AsyncSession) -> FeeType:
    return (await session.scalars(select(FeeType).where(FeeType.code == "ANNUAL_SUB"))).one()


def _pretend_today(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    class _Today(date):
        @classmethod
        def today(cls) -> date:
            return day

    monkeypatch.setattr(beat, "date", _Today)


async def test_a_new_sacco_is_not_charging(test_engine: AsyncEngine, schema: str) -> None:
    async with _open(test_engine, schema) as session:
        assert (await _annual_fee(session)).charging_starts_on is None
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 0
    assert await _rows(test_engine, schema, "SELECT id FROM journal_entries") == []


async def test_confirmed_fee_waits_for_its_date_then_charges_once(
    test_engine: AsyncEngine,
    schema: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        start = svc.next_scheduled_date(fee, date.today() + timedelta(days=1))
        preview = await svc.preview(fee, starts_on=start)
        await svc.confirm(fee, starts_on=start)

    _pretend_today(monkeypatch, start - timedelta(days=1))
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 0

    _pretend_today(monkeypatch, start)
    charged = await beat._assess_scheduled_for_tenant(schema, test_engine)
    assert charged == preview.members_to_charge == 2
    rows = await _rows(
        test_engine,
        schema,
        "SELECT SUM(amount), MIN(period_start), MAX(period_end) FROM fee_assessments",
    )
    assert rows == [(preview.total, preview.period_start, preview.period_end)]

    # The same day again, and any later day of the same year.
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 0
    _pretend_today(monkeypatch, start + timedelta(days=200))
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 0


async def test_late_start_charges_again_on_the_previewed_date(
    test_engine: AsyncEngine, schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting the day before the yearly date means two charges a day apart.

    The preview has to say so, and the job has to do exactly what it said.
    """
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        yearly = svc.next_scheduled_date(fee, date.today() + timedelta(days=2))
        start = yearly - timedelta(days=1)
        preview = await svc.preview(fee, starts_on=start)
        assert preview.next_charge_on == yearly
        assert preview.next_charge_soon
        await svc.confirm(fee, starts_on=start)

    _pretend_today(monkeypatch, start)
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 2
    _pretend_today(monkeypatch, preview.next_charge_on)
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 2


async def test_yearly_charge_falls_on_the_scheduled_day_once_per_period(
    test_engine: AsyncEngine, schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _run(test_engine, schema, CONFIRM_ANNUAL_FEE)
    charged = []
    for day in (
        date(2027, 1, 1), date(2027, 1, 2), date(2027, 12, 31),
        date(2028, 1, 1), date(2028, 1, 2), date(2028, 12, 31), date(2029, 1, 1),
    ):
        _pretend_today(monkeypatch, day)
        charged.append(await beat._assess_scheduled_for_tenant(schema, test_engine))
    assert charged == [2, 0, 0, 2, 0, 0, 2]
    assert await _rows(
        test_engine,
        schema,
        "SELECT period_start, COUNT(*) FROM fee_assessments GROUP BY 1 ORDER BY 1",
    ) == [(date(2027, 1, 1), 2), (date(2028, 1, 1), 2), (date(2029, 1, 1), 2)]


@pytest.mark.parametrize("covered_until", [date(2027, 6, 30), date(2027, 12, 31)])
async def test_a_charge_entered_by_hand_is_not_doubled_in_the_same_period(
    test_engine: AsyncEngine,
    schema: str,
    monkeypatch: pytest.MonkeyPatch,
    covered_until: date,
) -> None:
    """Staff may type any period; its last day must not trigger the old year."""
    await _run(test_engine, schema, CONFIRM_ANNUAL_FEE)
    async with _open(test_engine, schema) as session:
        fee = await _annual_fee(session)
        for number in ("M-1", "M-2"):
            member = await session.scalar(
                text("SELECT id FROM members WHERE member_number = :n"), {"n": number}
            )
            assert member is not None
            await FeeAssessmentService(session).assess(
                fee_type=fee,
                target_type="member",
                target_id=member,
                period_start=date(2027, 3, 1),
                period_end=covered_until,
                triggered_by_event_id=None,
                actor=uuid.uuid4(),
                idempotency_key=f"manual-{number}",
            )
    charged = []
    for day in (covered_until, covered_until + timedelta(days=1), date(2028, 1, 1)):
        _pretend_today(monkeypatch, day)
        charged.append(await beat._assess_scheduled_for_tenant(schema, test_engine))
    assert sum(charged) == 2
    assert await _rows(
        test_engine, schema, "SELECT MAX(period_start) FROM fee_assessments"
    ) == [(date(2028, 1, 1),)]


async def test_next_charge_warning_starts_at_60_days(
    test_engine: AsyncEngine, schema: str
) -> None:
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        yearly = svc.next_scheduled_date(fee, date.today() + timedelta(days=62))
        near = await svc.preview(fee, starts_on=yearly - timedelta(days=60))
        far = await svc.preview(fee, starts_on=yearly - timedelta(days=61))
        on_the_day = await svc.preview(fee, starts_on=yearly)
    assert near.next_charge_soon and near.next_charge_on == yearly
    assert not far.next_charge_soon
    assert on_the_day.next_charge_on.year == yearly.year + 1
    assert not on_the_day.next_charge_soon


async def test_no_close_together_warning_when_nobody_is_due_first(
    test_engine: AsyncEngine, schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Members already covered for the year are charged once, on the next date."""
    await _run(test_engine, schema, CONFIRM_ANNUAL_FEE)
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        yearly = svc.next_scheduled_date(fee, date.today() + timedelta(days=2))
    _pretend_today(monkeypatch, yearly - timedelta(days=1))
    assert await beat._assess_scheduled_for_tenant(schema, test_engine) == 2
    async with _open(test_engine, schema) as session:
        fee = await _annual_fee(session)
        fee.charging_starts_on = None  # switched off and on again: needs a new date
        preview = await ScheduledFeeService(session).preview(
            fee, starts_on=yearly - timedelta(days=1)
        )
    assert preview.members_to_charge == 0
    assert preview.next_charge_on == yearly
    assert not preview.next_charge_soon


async def test_preview_counts_only_who_would_be_charged(test_engine: AsyncEngine, schema: str) -> None:
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        today = date.today()
        period_start, period_end = svc.cycle(fee, today)

        before = await svc.preview(fee, starts_on=today)
        assert (before.active_members, before.members_to_charge) == (2, 2)
        assert (before.amount_each, before.total) == (Decimal("50000"), Decimal("100000"))
        assert before.first_charge_on == today

        paid_up = await session.scalar(text("SELECT id FROM members WHERE member_number = 'M-1'"))
        assert paid_up is not None
        await FeeAssessmentService(session).assess(
            fee_type=fee,
            target_type="member",
            target_id=paid_up,
            period_start=period_start,
            period_end=period_end,
            triggered_by_event_id=None,
            actor=uuid.uuid4(),
            idempotency_key="manual-test",
        )
        after = await svc.preview(fee, starts_on=today)
        assert (after.active_members, after.members_to_charge) == (2, 1)
        assert after.total == Decimal("50000")


async def test_waived_member_is_not_charged_again_this_year(test_engine: AsyncEngine, schema: str) -> None:
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        today = date.today()
        period_start, period_end = svc.cycle(fee, today)
        member = await session.scalar(text("SELECT id FROM members WHERE member_number = 'M-1'"))
        assert member is not None
        assessment = await FeeAssessmentService(session).assess(
            fee_type=fee,
            target_type="member",
            target_id=member,
            period_start=period_start,
            period_end=period_end,
            triggered_by_event_id=None,
            actor=uuid.uuid4(),
            idempotency_key="manual-test",
        )
        assessment.status = "waived"
        await session.flush()
        assert [m.member_number for m in await svc.members_due(fee, today)] == ["M-2"]


async def test_preview_defaults_to_the_next_yearly_date(test_engine: AsyncEngine, schema: str) -> None:
    async with _open(test_engine, schema) as session:
        fee = await _annual_fee(session)
        preview = await ScheduledFeeService(session).preview(fee)
        assert (preview.first_charge_on.month, preview.first_charge_on.day) == (1, 1)
        assert preview.first_charge_on >= date.today()
        assert preview.period_start == preview.first_charge_on


async def test_confirm_rules(test_engine: AsyncEngine, schema: str) -> None:
    async with _open(test_engine, schema) as session:
        svc = ScheduledFeeService(session)
        fee = await _annual_fee(session)
        today = date.today()

        with pytest.raises(ValueError, match="past"):
            await svc.confirm(fee, starts_on=today - timedelta(days=1))

        # The date can move until it arrives; repeating the request is harmless.
        await svc.confirm(fee, starts_on=today + timedelta(days=30))
        await svc.confirm(fee, starts_on=today)
        await svc.confirm(fee, starts_on=today)
        with pytest.raises(FeeChargingNotAllowed, match="already"):
            await svc.confirm(fee, starts_on=today + timedelta(days=30))

        fee.charging_starts_on = None
        fee.is_active = False
        with pytest.raises(FeeChargingNotAllowed, match="switched off"):
            await svc.confirm(fee, starts_on=today)
        fee.is_active = True
        fee.applicable_to = "loan"
        with pytest.raises(FeeChargingNotAllowed, match="member fees"):
            await svc.preview(fee)
        fee.applicable_to, fee.trigger_kind = "member", "manual"
        with pytest.raises(FeeChargingNotAllowed, match="schedule"):
            await svc.preview(fee)


@pytest.mark.parametrize(
    ("key", "active", "keeps_running"),
    [("sched-old", True, True), ("manual-old", True, False), ("sched-old", False, False)],
)
async def test_upgrading_an_old_sacco(
    test_engine: AsyncEngine,
    schema: str,
    key: str,
    active: bool,
    keeps_running: bool,
) -> None:
    """Only a fee the job has really been charging carries on after 026."""
    async with _open(test_engine, schema) as session:
        fee = await _annual_fee(session)
        member = await session.scalar(text("SELECT id FROM members WHERE member_number = 'M-1'"))
        assert member is not None
        period_start, period_end = ScheduledFeeService.cycle(fee, date.today())
        await FeeAssessmentService(session).assess(
            fee_type=fee,
            target_type="member",
            target_id=member,
            period_start=period_start,
            period_end=period_end,
            triggered_by_event_id=None,
            actor=uuid.uuid4(),
            idempotency_key=key,
        )
        fee.is_active = active

    command.downgrade(_config(schema), "025")
    run_tenant_migrations(schema)

    rows = await _rows(
        test_engine,
        schema,
        "SELECT ft.charging_starts_on IS NOT NULL, "
        "ft.charging_starts_on IS NOT DISTINCT FROM fa.assessed_at::date "
        "FROM fee_types ft JOIN fee_assessments fa ON fa.fee_type_id = ft.id",
    )
    assert rows == [(keeps_running, keeps_running)]
    charged = await beat._assess_scheduled_for_tenant(schema, test_engine)
    assert charged == (1 if keeps_running else 0)  # M-2 is the one still due


async def test_upgrade_does_not_start_the_repaired_annual_fee(
    test_engine: AsyncEngine, seeded_schema: str  # noqa: F811
) -> None:
    """An old SACCO whose annual fee never worked: 024 repairs it, 026 holds it."""
    command.downgrade(_config(seeded_schema), "023")
    await _run(
        test_engine,
        seeded_schema,
        "UPDATE fee_types SET gl_income_account_code = '4101', "
        "gl_receivable_account_code = '1201' WHERE code = 'ANNUAL_SUB'",
        _ADD_MEMBERS,
    )
    run_tenant_migrations(seeded_schema)
    assert await beat._assess_scheduled_for_tenant(seeded_schema, test_engine) == 0
    assert await _rows(test_engine, seeded_schema, "SELECT id FROM fee_assessments") == []


async def _create_scheduled_fee(client: AsyncClient, headers: dict[str, str]) -> str:
    codes = {}
    for account_type, purpose in (("income", "fee_income"), ("asset", "fee_receivable")):
        r = await client.post(
            "/ledger/accounts",
            json={"name": purpose, "account_type": account_type, "purpose": purpose},
            headers=headers,
        )
        assert r.status_code == 201, r.text
        codes[purpose] = r.json()["code"]
    r = await client.post(
        "/fees/types",
        json={
            "name": f"Yearly {uuid.uuid4().hex[:6]}",
            "applicable_to": "member",
            "amount": "1000",
            "currency": "UGX",
            "trigger_kind": "schedule",
            "gl_income_account_code": codes["fee_income"],
            "gl_receivable_account_code": codes["fee_receivable"],
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["charging_starts_on"] is None
    assert r.json()["charging_status"] == "not_confirmed"
    return str(r.json()["id"])


@pytest.mark.real_permissions
async def test_api_admin_previews_and_confirms(test_engine: AsyncEngine) -> None:
    seeded = Seeded()
    fee_id = None
    try:
        admin = operator_headers(
            await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded)
        )
        manager = operator_headers(
            await _seed_tenant_user(test_engine, TEST_TENANT_SCHEMA, seeded=seeded, is_admin=False)
        )
        async with tenant_db_override(test_engine, TEST_TENANT_SCHEMA), _client() as c:
            fee_id = await _create_scheduled_fee(c, admin)
            url = f"/fees/types/{fee_id}"
            tomorrow = (date.today() + timedelta(days=1)).isoformat()
            body = {"starts_on": tomorrow}

            assert (await c.get(f"{url}/charging-preview", headers=manager)).status_code == 403
            r = await c.post(f"{url}/confirm-charging", json=body, headers=manager)
            assert r.status_code == 403

            r = await c.get(
                f"{url}/charging-preview", params={"starts_on": tomorrow}, headers=admin
            )
            assert r.status_code == 200, r.text
            assert r.json()["first_charge_on"] == tomorrow
            r = await c.get(
                f"{url}/charging-preview", params={"starts_on": "2020-01-01"}, headers=admin
            )
            assert r.status_code == 400

            r = await c.post(f"{url}/confirm-charging", json=body, headers=admin)
            assert r.status_code == 200, r.text
            assert r.json()["charging_status"] == "starts_later"

            logged = await _rows(
                test_engine,
                TEST_TENANT_SCHEMA,
                "SELECT before_state->>'charging_starts_on', after_state->>'charging_starts_on', "  # noqa: S608
                "actor_id::text FROM audit_log "
                f"WHERE table_name = 'fee_types' AND record_id = '{fee_id}' "
                "AND operation = 'update'",
            )
            assert logged == [(None, tomorrow, admin["X-Tenant-Actor-ID"])]

            # Off and on again: charging must be confirmed afresh.
            r = await c.patch(url, json={"is_active": False}, headers=admin)
            assert r.json()["charging_status"] == "off"
            r = await c.get(f"{url}/charging-preview", headers=admin)
            assert r.status_code == 409
            r = await c.patch(url, json={"is_active": True}, headers=admin)
            assert r.json()["charging_status"] == "not_confirmed"

            missing = f"/fees/types/{uuid.uuid4()}"
            assert (await c.get(f"{missing}/charging-preview", headers=admin)).status_code == 404
            r = await c.post(f"{missing}/confirm-charging", json=body, headers=admin)
            assert r.status_code == 404
    finally:
        if fee_id:
            await _run(
                test_engine,
                TEST_TENANT_SCHEMA,
                f"DELETE FROM fee_types WHERE id = '{fee_id}'",  # noqa: S608
                "DELETE FROM chart_of_accounts WHERE name IN ('fee_income', 'fee_receivable')",
            )
        await seeded.cleanup(test_engine)
