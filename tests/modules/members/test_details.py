"""Correcting a member's details: saved at once, or asked for and approved."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
import redis.asyncio as aioredis
from httpx import Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.core.audit.models import TenantAuditLog
from app.core.config import get_settings
from app.core.notifications.models import TenantNotificationEvent
from app.core.notifications.seed_templates import seed_default_templates
from app.modules.iam.reset_links import _code_key, _key
from app.modules.iam.sessions.models import MemberSession
from app.modules.maker_checker.models.tenant import TenantApprovalRequest
from app.modules.members.models import KycSubmission, Member
from tests.security.conftest import TEST_TENANT_SCHEMA, _seed_member, _tenant_session, member_headers
from tests.security.staff_roles import Sacco, sacco

pytestmark = pytest.mark.real_permissions

REASON = "Matches the ID card shown"


class Desk:
    """A SACCO with a loan officer, a manager and Ann, a member with portal access."""

    def __init__(self, x: Sacco) -> None:
        self.x = x
        self.tag = uuid.uuid4().hex[:8]

    async def open(self) -> None:
        self.officer = await self.x.staff("Loan officer")
        self.manager = await self.x.staff("Manager")
        self.ann = await self.member("ann")

    def email(self, name: str) -> str:
        return f"{name}-{self.tag}@example.com"

    async def member(self, name: str, **values: Any) -> uuid.UUID:
        found = await _seed_member(
            self.x.engine, TEST_TENANT_SCHEMA, email=self.email(name), seeded=self.x.seeded
        )
        await self.put(found, full_name=name.title(), **values)
        return found

    async def put(self, member: uuid.UUID, **values: Any) -> None:
        async with _tenant_session(self.x.engine, TEST_TENANT_SCHEMA) as s:
            row = await s.get(Member, member)
            for field, value in values.items():
                setattr(row, field, value)

    async def row(self, member: uuid.UUID | None = None) -> Member:
        async with _tenant_session(self.x.engine, TEST_TENANT_SCHEMA) as s:
            return await s.get_one(Member, member or self.ann)

    async def all(self, statement: Any) -> list[Any]:
        async with _tenant_session(self.x.engine, TEST_TENANT_SCHEMA) as s:
            return list(await s.scalars(statement))

    async def edit(
        self, seen: dict[str, Any], member: uuid.UUID | None = None, who: Any = None, **values: Any
    ) -> Response:
        return await self.x.call(
            who or self.officer, "PATCH", f"/members/{member or self.ann}",
            {"values": values, "seen": seen},
        )

    async def ask(
        self, seen: dict[str, Any], member: uuid.UUID | None = None, who: Any = None,
        key: str | None = None, **values: Any
    ) -> Response:
        return await self.x.call(
            who or self.officer, "POST", f"/members/{member or self.ann}/identity-changes",
            {"values": values, "seen": seen, "reason": REASON,
             "idempotency_key": key or f"id-{uuid.uuid4()}"},
        )

    async def decide(self, asked: Response, who: Any = None) -> Response:
        assert asked.status_code == 202, asked.text
        return await self.x.call(
            who or self.manager, "POST",
            f"/approvals/{asked.json()['approval_request_id']}/approve", {},
        )


@asynccontextmanager
async def desk(engine: AsyncEngine) -> AsyncIterator[Desk]:
    async with sacco(engine) as x:
        d = Desk(x)
        try:
            await d.open()
            yield d
        finally:
            async with _tenant_session(engine, TEST_TENANT_SCHEMA) as s:
                for table in ("kyc_submissions", "member_sessions"):
                    await s.execute(text(f"DELETE FROM {table}"))  # noqa: S608
                await s.execute(text("DELETE FROM audit_log WHERE table_name = 'members'"))


# ── Contact details ──────────────────────────────────────────────────────────


async def test_contact_details_are_saved_and_the_audit_log_shows_old_and_new(
    test_engine: AsyncEngine,
) -> None:
    async with desk(test_engine) as d:
        await d.put(d.ann, phone="+256700000001", occupation="Farmer")
        before = (await d.row()).updated_at
        seen = {"phone": "+256700000001", "occupation": "Farmer", "next_of_kin_name": None}
        reply = await d.edit(
            seen, phone=" +256700000002 ", occupation="  ", next_of_kin_name="Ben"
        )
        assert reply.status_code == 200, reply.text
        member = reply.json()["member"]
        assert (member["phone"], member["occupation"], member["next_of_kin_name"]) == (
            "+256700000002", None, "Ben")
        assert (await d.row()).updated_at > before  # what the search index goes by

        [entry] = await d.all(
            select(TenantAuditLog)
            .where(TenantAuditLog.record_id == d.ann, TenantAuditLog.actor_id == d.officer)
        )
        assert (entry.before_state["phone"], entry.after_state["phone"]) == (
            "+256700000001", "+256700000002")
        assert (entry.before_state["occupation"], entry.after_state["occupation"]) == (
            "Farmer", None)

        # The same edit sent again (a retry) is fine and changes nothing.
        again = await d.edit(seen, phone="+256700000002", occupation="", next_of_kin_name="Ben")
        assert again.status_code == 200
        assert len(await d.all(
            select(TenantAuditLog.id).where(TenantAuditLog.actor_id == d.officer))) == 1


async def test_two_people_editing_at_once(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        await d.put(d.ann, phone="0700000001", occupation="Farmer")
        seen = {"phone": "0700000001"}
        replies = await asyncio.gather(
            d.edit(seen, phone="0700000002"), d.edit(seen, who=d.manager, phone="0700000003")
        )
        assert sorted(r.status_code for r in replies) == [200, 409]
        [refused] = [r for r in replies if r.status_code == 409]
        assert "phone was changed since you opened the form" in refused.json()["detail"]
        [saved] = [r for r in replies if r.status_code == 200]
        assert (await d.row()).phone == saved.json()["member"]["phone"]

        # Different fields don't get in each other's way.
        replies = await asyncio.gather(
            d.edit({"occupation": "Farmer"}, occupation="Trader"),
            d.edit({"next_of_kin_name": None}, who=d.manager, next_of_kin_name="Ben"),
        )
        assert [r.status_code for r in replies] == [200, 200]
        row = await d.row()
        assert (row.occupation, row.next_of_kin_name) == ("Trader", "Ben")


async def test_a_shared_phone_is_a_note_not_a_refusal(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        ben = await d.member("ben", phone="0701 234 567")
        reply = await d.edit({"phone": None}, phone="+256701234567")
        assert reply.status_code == 200
        assert reply.json()["same_phone"] == [(await d.row(ben)).member_number]


@pytest.mark.parametrize("values", [
    {"phone": "call me"}, {"gender": None}, {"full_name": "Mallory"}, {"email": "m@example.com"},
    {"status": "active"}, {"national_id_number": "X"}, {},
])
async def test_contact_edit_refuses_bad_values_and_identity_fields(
    test_engine: AsyncEngine, values: dict[str, Any]
) -> None:
    async with desk(test_engine) as d:
        assert (await d.edit(dict.fromkeys(values), **values)).status_code == 422


async def test_who_may_do_what(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        cashier = await d.x.staff("Cashier")
        admin = await d.x.staff(is_admin=True)
        seen = {"full_name": "Ann"}
        for who in (cashier, admin):
            assert (await d.edit({"phone": None}, who=who, phone="0700000002")).status_code == 403
            assert (await d.ask(seen, who=who, full_name="Anna")).status_code == 403
        assert (await d.ask(seen, who=d.manager, full_name="Anna")).status_code == 403
        asked = await d.ask(seen, full_name="Anna")
        for who in (cashier, d.officer):
            assert (await d.decide(asked, who)).status_code == 403
        # Holding both roles doesn't let anyone approve their own request.
        both = await d.x.staff("Loan officer", "Manager")
        ben = await d.member("ben")
        own = await d.ask({"full_name": "Ben"}, ben, who=both, full_name="Benjamin")
        refused = await d.decide(own, both)
        assert (refused.status_code, refused.json()["detail"]) == (
            400, "Self-approval is forbidden")
        assert (await d.row()).full_name == "Ann"
        assert (await d.decide(asked, admin)).json()["status"] == "executed"
        assert (await d.row()).full_name == "Anna"


# ── Identity ─────────────────────────────────────────────────────────────────


async def test_identity_waits_for_approval_and_the_log_shows_old_and_new(
    test_engine: AsyncEngine,
) -> None:
    async with desk(test_engine) as d:
        await d.put(d.ann, national_id_number="CM-1")
        with capture_logs() as logs:
            asked = await d.ask(
                {"full_name": "Ann", "date_of_birth": "1990-01-01", "national_id_number": "CM-1"},
                full_name="Ann Akello", date_of_birth="1991-02-03", national_id_number="CM-2",
            )
            row = await d.row()
            assert (row.full_name, row.national_id_number) == ("Ann", "CM-1")  # nothing yet
            [request] = await d.all(select(TenantApprovalRequest))
            assert request.payload["changes"] == [
                {"field": "full_name", "before": "Ann", "after": "Ann Akello"},
                {"field": "date_of_birth", "before": "1990-01-01", "after": "1991-02-03"},
                {"field": "national_id_number", "before": "CM-1", "after": "CM-2"},
            ]
            done = await d.decide(asked)
        assert done.json()["status"] == "executed", done.text
        row = await d.row()
        assert (row.full_name, row.date_of_birth, row.national_id_number) == (
            "Ann Akello", date(1991, 2, 3), "CM-2")
        for secret in ("Akello", "CM-1", "CM-2", "1991-02-03"):
            assert secret not in str(logs)

        entries = {
            e.operation: e
            for e in await d.all(select(TenantAuditLog).where(
                TenantAuditLog.record_id == d.ann, TenantAuditLog.actor_id.is_not(None)))
        }
        assert entries["identity_change_requested"].actor_id == d.officer
        change = entries["identity_change"]
        assert change.actor_id == d.manager
        assert change.before_state == {
            "full_name": "Ann", "date_of_birth": "1990-01-01", "national_id_number": "CM-1"}
        assert change.after_state["full_name"] == "Ann Akello"
        assert change.after_state["requested_by"] == str(d.officer)
        assert entries["update"].before_state["national_id_number"] == "CM-1"
        assert entries["update"].after_state["national_id_number"] == "CM-2"


async def test_an_approval_that_came_too_late_changes_nothing(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        asked = await d.ask({"full_name": "Ann"}, full_name="Anna")
        await d.put(d.ann, full_name="Annette")
        late = await d.decide(asked)
        assert late.status_code == 400
        assert "name was changed since this was asked for" in late.json()["detail"]
        assert (await d.row()).full_name == "Annette"
        [request] = await d.all(select(TenantApprovalRequest))
        assert request.status == "pending"  # so it can be rejected
        # A stale form is refused when asking, too.
        reply = await d.ask({"full_name": "Ann"}, full_name="Anna")
        assert reply.status_code == 409


async def test_one_request_at_a_time_and_a_retry_is_the_same_request(
    test_engine: AsyncEngine,
) -> None:
    async with desk(test_engine) as d:
        seen = {"full_name": "Ann", "email": d.email("ann")}
        # The form also sends fields nobody touched.
        same = {"full_name": "Anna", "email": d.email("ann")}
        twice = await asyncio.gather(*(d.ask(seen, key="same-key", **same) for _ in range(2)))
        assert [r.status_code for r in twice] == [202, 202]
        assert twice[0].json() == twice[1].json()
        other = await d.ask(seen, key="same-key", full_name="Hannah")
        assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")
        second = await d.ask(seen, full_name="Hannah")
        assert second.status_code == 409
        assert "already waiting for approval" in second.json()["detail"]
        nothing = await d.ask({"full_name": "Ben"}, await d.member("ben"), full_name="Ben")
        assert "nothing would change" in nothing.json()["detail"]
        assert len(await d.all(select(TenantApprovalRequest))) == 1


async def test_two_approvers_at_once_change_it_once(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        other = await d.x.staff("Manager")
        asked = await d.ask({"full_name": "Ann"}, full_name="Anna")
        replies = await asyncio.gather(d.decide(asked), d.decide(asked, other))
        assert sorted(r.status_code for r in replies) == [200, 400]
        assert len(await d.all(select(TenantAuditLog.id).where(
            TenantAuditLog.operation == "identity_change"))) == 1


@pytest.mark.parametrize(("field", "theirs", "ours"), [
    ("national_id_number", {"national_id_number": "cm-77"}, {"national_id_number": "CM-77"}),
    ("id_document_number", {"id_document_type": "passport", "id_document_number": "B1"},
     {"id_document_type": "passport", "id_document_number": "b1"}),
    ("email", {}, {}),
])
async def test_nobody_gets_another_members_id_or_email(
    test_engine: AsyncEngine, field: str, theirs: dict[str, str], ours: dict[str, str]
) -> None:
    async with desk(test_engine) as d:
        ben = await d.member("ben", **theirs)
        ours = ours or {"email": d.email("ben").upper()}
        seen = {**dict.fromkeys(ours), "email": d.email("ann")}
        refused = await d.ask(seen, **ours)
        assert refused.status_code == 409
        number = (await d.row(ben)).member_number
        assert refused.json()["detail"].startswith(f"Member {number} already has this")
        # Free when asked, taken by the time it is approved.
        value = getattr(await d.row(ben), field)
        await d.put(ben, **{field: None})
        asked = await d.ask(seen, **ours)
        await d.put(ben, **{field: value})
        late = await d.decide(asked)
        assert late.status_code == 400 and number in late.json()["detail"]


async def test_two_members_cannot_be_given_the_same_document_at_once(
    test_engine: AsyncEngine,
) -> None:
    async with desk(test_engine) as d:
        ben = await d.member("ben")
        new = {"id_document_type": "passport", "id_document_number": "B9"}
        asked = [await d.ask(dict.fromkeys(new), m, **new) for m in (d.ann, ben)]
        replies = await asyncio.gather(*(d.decide(a) for a in asked))
        assert sorted(r.status_code for r in replies) == [200, 400]
        assert sorted([(await d.row()).id_document_number or "",
                       (await d.row(ben)).id_document_number or ""]) == ["", "B9"]


@pytest.mark.parametrize("values", [
    {"full_name": " "}, {"full_name": None}, {"date_of_birth": "2999-01-01"},
    {"date_of_birth": "1800-01-01"}, {"date_of_birth": None}, {"email": "not-an-email"},
    {"id_document_type": "library card"}, {"phone": "0700000001"},
])
async def test_identity_refuses_bad_values(
    test_engine: AsyncEngine, values: dict[str, Any]
) -> None:
    async with desk(test_engine) as d:
        assert (await d.ask(dict.fromkeys(values), **values)).status_code == 422


async def test_an_id_cannot_expire_before_it_was_issued(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        await d.put(d.ann, id_issued_date=date(2020, 1, 1))
        reply = await d.ask({"id_expiry_date": None}, id_expiry_date="2019-01-01")
        assert reply.status_code == 409 and "expire before" in reply.json()["detail"]


async def test_members_who_left_are_kept_as_they_were(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        asked = await d.ask({"full_name": "Ann"}, full_name="Anna")
        leaving = await d.x.call(
            d.officer, "POST", f"/members/{d.ann}/status-change",
            {"new_status": "exited", "idempotency_key": "bye"},
        )
        assert (await d.decide(leaving)).json()["status"] == "executed"
        requests = {r.operation_type: r for r in await d.all(select(TenantApprovalRequest))}
        withdrawn = requests["members.change_identity"]
        assert (withdrawn.status, withdrawn.rejection_reason) == ("cancelled", "The member has left.")
        assert (await d.decide(asked)).status_code == 400
        for reply in (await d.edit({"phone": None}, phone="0700000001"),
                      await d.ask({"full_name": "Ann"}, full_name="Anna")):
            assert reply.status_code == 409 and "has left" in reply.json()["detail"]
        missing = await d.edit({"phone": None}, uuid.uuid4(), phone="0700000001")
        assert missing.status_code == 404


# ── Sign-in email ────────────────────────────────────────────────────────────


async def _signed_in(d: Desk, redis: Any) -> uuid.UUID:
    """Ann has a session, an unused emailed link and an unused code."""
    async with _tenant_session(d.x.engine, TEST_TENANT_SCHEMA) as s:
        session = MemberSession(
            member_id=d.ann, jti=str(uuid.uuid4()), created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        s.add(session)
        await s.flush()
        session_id = session.id
        await seed_default_templates(s)
    await redis.set(_key("member", d.ann), "digest")
    await redis.set(_code_key("member", d.ann), "the-jti")
    await redis.set("iam:pwreset:the-jti", "1")
    return session_id


async def _left_open(d: Desk, redis: Any, session_id: uuid.UUID) -> list[bool]:
    [session] = await d.all(select(MemberSession).where(MemberSession.id == session_id))
    keys = (_key("member", d.ann), _code_key("member", d.ann), "iam:pwreset:the-jti")
    return [session.revoked_at is None, *[bool(await redis.exists(k)) for k in keys]]


async def test_a_new_email_signs_out_ends_links_and_tells_the_old_address(
    test_engine: AsyncEngine,
) -> None:
    redis = aioredis.from_url(get_settings().redis_url)
    async with desk(test_engine) as d:
        session = await _signed_in(d, redis)
        old = d.email("ann")
        asked = await d.ask({"email": old}, email=d.email("New").upper())
        assert await _left_open(d, redis, session) == [True] * 4  # nothing until approved
        assert (await d.decide(asked)).json()["status"] == "executed"

        assert (await d.row()).email == d.email("new")
        assert await _left_open(d, redis, session) == [False] * 4
        [notice] = await d.all(select(TenantNotificationEvent).where(
            TenantNotificationEvent.event_code == "member_email_changed"))
        assert (notice.recipient_email, notice.recipient_user_id) == (old, d.ann)
        assert d.email("new") not in str(notice.context)  # a stranger may read the old inbox
        [event] = await d.all(select(TenantAuditLog).where(
            TenantAuditLog.operation == "sign_in_email_changed"))
        assert (event.actor_id, event.after_state) == (d.manager, {"sessions_ended": 1})
    await redis.aclose()


async def test_a_name_change_leaves_sign_in_alone(test_engine: AsyncEngine) -> None:
    redis = aioredis.from_url(get_settings().redis_url)
    async with desk(test_engine) as d:
        session = await _signed_in(d, redis)
        await d.decide(await d.ask({"full_name": "Ann"}, full_name="Anna"))
        assert await _left_open(d, redis, session) == [True] * 4
    await redis.aclose()


async def test_an_email_somebody_signs_in_with_cannot_be_removed(test_engine: AsyncEngine) -> None:
    async with desk(test_engine) as d:
        seen = {"email": d.email("ann")}
        refused = await d.ask(seen, email="")
        assert refused.status_code == 409 and "not removed" in refused.json()["detail"]
        await d.put(d.ann, portal_enabled=False)
        assert (await d.decide(await d.ask(seen, email=""))).json()["status"] == "executed"
        assert (await d.row()).email is None


# ── KYC submissions waiting at the same time ─────────────────────────────────


async def _submit_kyc(d: Desk, **values: str | None) -> uuid.UUID:
    reply = await d.x.c.post("/member/me/kyc", json=values, headers=member_headers(d.ann))
    assert reply.status_code == 201, reply.text
    return uuid.UUID(reply.json()["id"])


async def test_a_waiting_kyc_submission_does_not_bring_old_details_back(
    test_engine: AsyncEngine,
) -> None:
    async with desk(test_engine) as d:
        await d.put(d.ann, phone="0700000001", national_id_number="CM-1", occupation="Farmer")
        submission = await _submit_kyc(
            d, phone="0700000001", national_id_number="CM-1", occupation="Trader",
            email=d.email("ann"),
        )
        await d.edit({"phone": "0700000001", "occupation": "Farmer"},
                     phone="0700000002", occupation="Teacher")
        await d.decide(await d.ask({"national_id_number": "CM-1"}, national_id_number="CM-2"))

        approved = await d.x.call(
            d.manager, "POST", f"/members/kyc-submissions/{submission}/approve")
        assert approved.status_code == 200, approved.text
        row = await d.row()
        # Corrected by staff: kept. Asked for by the member: applied.
        assert (row.phone, row.national_id_number, row.occupation) == (
            "0700000002", "CM-2", "Trader")


async def test_a_new_email_through_kyc_is_handled_the_same_way(test_engine: AsyncEngine) -> None:
    redis = aioredis.from_url(get_settings().redis_url)
    async with desk(test_engine) as d:
        session = await _signed_in(d, redis)
        blank = await _submit_kyc(d, phone="0700000001")
        refused = await d.x.call(d.manager, "POST", f"/members/kyc-submissions/{blank}/approve")
        assert refused.status_code == 409 and "signs in with" in refused.json()["detail"]
        submission = await _submit_kyc(d, email=d.email("new"))
        reply = await d.x.call(
            d.manager, "POST", f"/members/kyc-submissions/{submission}/approve")
        assert reply.status_code == 200, reply.text
        assert await _left_open(d, redis, session) == [False] * 4
        [notice] = await d.all(select(TenantNotificationEvent).where(
            TenantNotificationEvent.event_code == "member_email_changed"))
        assert notice.recipient_email == d.email("ann")
        assert [s.status for s in await d.all(select(KycSubmission))] == ["approved"]
    await redis.aclose()
