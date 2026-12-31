"""Every refused sign-in and refused password code leaves an audit entry, without
telling the visitor whether the account exists and without keeping what they typed.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

import app.core.db as core_db
from app.core.config import get_settings
from app.modules.iam.passwords import service as passwords
from app.modules.iam.reset_tokens import make_reset_token
from tests.live_app import SCHEMA, BrokenSave, Reply, World, call, world

RIGHT = "Right-Password-2026"
TRIED = "Tried-Password-2026"
KINDS = ["staff", "platform", "member"]


@dataclass
class Audience:
    base: str
    users: str  # table holding the account
    log: str
    slug: dict[str, str]
    account: uuid.UUID
    closed: str  # column that shuts the account


def _audience(sacco: World, kind: str) -> Audience:
    slug = {"X-Tenant-Slug": sacco.staff["X-Tenant-Slug"]}
    log = f"{SCHEMA}.audit_log"
    if kind == "staff":
        account = uuid.UUID(sacco.staff["X-Tenant-Actor-ID"])
        return Audience("/auth", f"{SCHEMA}.tenant_users", log, slug, account, "is_active")
    if kind == "member":
        return Audience(
            "/member/auth", f"{SCHEMA}.members", log, slug, sacco.member_id, "portal_enabled"
        )
    account = uuid.UUID(sacco.platform["X-Platform-Actor-ID"])
    return Audience(
        "/platform/auth", "platform.platform_users", "platform.audit_log", {}, account, "is_active"
    )


async def _set(engine: AsyncEngine, who: Audience, assignment: str, **values: object) -> str:
    async with engine.begin() as conn:
        email = await conn.scalar(
            text(f"UPDATE {who.users} SET {assignment} WHERE id = :id RETURNING email"),  # noqa: S608
            {"id": who.account, **values},
        )
    return str(email)


async def _give_password(engine: AsyncEngine, who: Audience) -> str:
    """Give the account a password; returns its email."""
    return await _set(engine, who, "hashed_password = :h", h=passwords.hash_password(RIGHT))


async def _sign_in(who: Audience, email: str, password: str, ip: str = "203.0.113.7") -> Reply:
    return await call(
        "POST",
        f"{who.base}/token",
        {**who.slug, "X-Forwarded-For": ip},
        {"email": email, "password": password},
    )


async def _entries(engine: AsyncEngine, who: Audience) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT operation, actor_type, actor_id, actor_label, after_state, "  # noqa: S608
                "occurred_at "
                f"FROM {who.log} WHERE operation IN "
                "('login_failed', 'login_locked', 'password_reset_failed') ORDER BY occurred_at"
            )
        )
        return [dict(r) for r in rows.mappings()]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_wrong_password_is_recorded(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        email = await _give_password(test_engine, who)
        assert (await _sign_in(who, email, TRIED)).status == 401

        [entry] = await _entries(test_engine, who)
        assert entry["operation"] == "login_failed"
        assert (entry["actor_id"], entry["actor_label"]) == (who.account, email)
        assert entry["after_state"]["reason"] == "bad_password"
        assert entry["after_state"]["ip_address"] == "203.0.113.7"
        assert entry["occurred_at"] is not None
        assert TRIED not in str(entry)


@pytest.mark.parametrize("kind", KINDS)
async def test_an_unknown_email_is_recorded_but_not_in_full(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        email = f"stranger-{uuid.uuid4().hex[:8]}@test.example"
        assert (await _sign_in(who, email, TRIED)).status == 401

        [entry] = await _entries(test_engine, who)
        assert (entry["actor_type"], entry["actor_id"]) == ("anonymous", None)
        assert entry["actor_label"] == "s***@test.example"
        assert entry["after_state"]["reason"] == "unknown_account"
        assert entry["after_state"]["ip_address"] == "203.0.113.7"
        assert "stranger" not in str(entry)
        assert TRIED not in str(entry)


@pytest.mark.parametrize("kind", KINDS)
async def test_a_closed_account_is_recorded_as_that_account(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        email = await _give_password(test_engine, who)
        await _set(test_engine, who, f"{who.closed} = false")
        assert (await _sign_in(who, email, RIGHT)).status == 401

        [entry] = await _entries(test_engine, who)
        assert entry["actor_id"] == who.account
        assert entry["after_state"]["reason"] == "account_not_active"


@pytest.mark.parametrize("kind", KINDS)
async def test_the_visitor_cannot_tell_whether_the_account_exists(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Same replies and the same slow step (the password check), lockout included."""
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        known = await _give_password(test_engine, who)
        checks = 0
        real = passwords.verify_password

        def counted(plain: str, hashed: str) -> bool:
            nonlocal checks
            checks += 1
            return real(plain, hashed)

        monkeypatch.setattr(passwords, "verify_password", counted)

        async def replies(email: str) -> list[tuple[int, bytes, int]]:
            nonlocal checks
            seen = []
            for _ in range(get_settings().auth_lockout_threshold + 1):
                checks = 0
                reply = await _sign_in(who, email, TRIED)
                seen.append((reply.status, reply.body, checks))
            return seen

        for_known = await replies(known)
        for_unknown = await replies(f"stranger-{uuid.uuid4().hex[:8]}@test.example")
        assert for_known == for_unknown
        assert [status for status, _, _ in for_known] == [401] * 5 + [423]
        assert [n for _, _, n in for_known] == [1] * 5 + [0]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_lockout_is_recorded(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        email = await _give_password(test_engine, who)
        for _ in range(5):
            await _sign_in(who, email, TRIED)
        # Even the right password is refused now, and that is recorded too.
        assert (await _sign_in(who, email, RIGHT)).status == 423

        entries = await _entries(test_engine, who)
        assert [e["operation"] for e in entries] == ["login_failed"] * 5 + ["login_locked"]
        # The attempt that caused the lock says so.
        assert ["locked_for_minutes" in e["after_state"] for e in entries[:5]] == [False] * 4 + [
            True
        ]
        assert entries[-1]["actor_id"] == who.account
        assert entries[-1]["after_state"]["reason"] == "locked"
        assert entries[-1]["after_state"]["ip_address"] == "203.0.113.7"


@pytest.mark.parametrize("kind", KINDS)
async def test_refused_password_codes_are_recorded(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        await _give_password(test_engine, who)
        secret = get_settings().app_secret_key
        expired, _ = make_reset_token(str(who.account), secret, ttl=-5)
        # Correctly signed, but never issued (or already used).
        used, _ = make_reset_token(str(who.account), secret)
        stranger, jti = make_reset_token(str(uuid.uuid4()), secret)
        redis = aioredis.from_url(get_settings().redis_url)
        await redis.set(f"iam:pwreset:{jti}", "1", ex=60)
        await redis.aclose()
        codes = {
            "made-up.code": ("invalid_code", None),
            expired: ("expired_code", who.account),
            used: ("used_code", who.account),
            stranger: ("unknown_account", None),
        }
        for code in codes:
            reply = await call(
                "POST",
                f"{who.base}/password-reset/confirm",
                {**who.slug, "X-Forwarded-For": "203.0.113.7"},
                {"token": code, "new_password": TRIED},
            )
            assert reply.status == 400

        entries = await _entries(test_engine, who)
        assert [e["operation"] for e in entries] == ["password_reset_failed"] * 4
        assert [(e["after_state"]["reason"], e["actor_id"]) for e in entries] == list(
            codes.values()
        )
        assert {e["after_state"]["ip_address"] for e in entries} == {"203.0.113.7"}
        for code in codes:
            assert code not in str(entries)
        assert TRIED not in str(entries)
        # Recording a refusal must not save the new password along with it.
        async with test_engine.connect() as conn:
            stored = await conn.scalar(
                text(f"SELECT hashed_password FROM {who.users} WHERE id = :id"),  # noqa: S608
                {"id": who.account},
            )
        assert passwords.verify_password(RIGHT, str(stored))


async def test_a_code_spent_by_someone_else_at_the_same_moment_changes_nothing(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new password is already on the account's row when the code turns out to be
    spent: recording the refusal must drop it, not save it."""
    from app.modules.iam.tenant_auth import service as tenant_auth

    async def already_checked(*_args: object, **_kwargs: object) -> None:
        return None

    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, "staff")
        await _give_password(test_engine, who)
        monkeypatch.setattr(tenant_auth, "require_unused", already_checked)
        code, _ = make_reset_token(str(who.account), get_settings().app_secret_key)
        reply = await call(
            "POST", "/auth/password-reset/confirm", who.slug, {"token": code, "new_password": TRIED}
        )
        assert reply.status == 400
        [entry] = await _entries(test_engine, who)
        assert entry["after_state"]["reason"] == "used_code"
        async with test_engine.connect() as conn:
            stored = await conn.scalar(
                text(f"SELECT hashed_password FROM {who.users} WHERE id = :id"),  # noqa: S608
                {"id": who.account},
            )
        assert passwords.verify_password(RIGHT, str(stored))


@pytest.mark.parametrize("kind", KINDS)
async def test_the_answer_is_the_same_when_the_entry_cannot_be_written(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, kind)
        email = await _give_password(test_engine, who)
        monkeypatch.setattr(
            core_db,
            "AsyncSessionFactory",
            async_sessionmaker(test_engine, expire_on_commit=False, class_=BrokenSave),
        )
        reply = await _sign_in(who, email, TRIED)
        assert reply.status == 401
        assert json.loads(reply.body) == {"detail": "Invalid credentials"}
        assert await _entries(test_engine, who) == []


@pytest.fixture
def _limits_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.mark.usefixtures("_limits_on")
async def test_one_address_cannot_fill_the_log(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New made-up emails never lock, so the limit per address is what stops them."""
    async with world(test_engine, monkeypatch) as sacco:
        who = _audience(sacco, "staff")
        ip = f"2001:db8::{uuid.uuid4().hex[:4]}"
        statuses = [
            (await _sign_in(who, f"x{n}-{uuid.uuid4().hex[:6]}@test.example", TRIED, ip)).status
            for n in range(20)
        ]
        written = len(await _entries(test_engine, who))
        assert 429 in statuses
        assert written == statuses.count(401)
        # 10 a minute, plus the few that refill while the test runs.
        assert written <= 13
