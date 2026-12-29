"""Emailed reset links: 15 minutes, single use, superseded by newer ones, and
never stored or logged. Real test Redis (db 15) + faked smtplib."""
from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from app.core.config import Settings, get_settings
from app.core.notifications import dispatcher, send_time
from app.core.notifications.beat import _dispatch_for_schema
from app.core.notifications.models import TenantNotificationEvent, TenantNotificationPreference
from app.core.notifications.seed_templates import seed_default_templates
from app.core.notifications.service import NotificationService
from app.modules.iam import reset_tokens
from app.modules.iam.member_auth.service import MemberAuthService
from app.modules.iam.passwords.service import verify_password
from app.modules.iam.platform_auth.service import PlatformAuthService
from app.modules.iam.reset_links import build_reset_link
from app.modules.iam.tenant_auth.service import TenantAuthService
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.iam.tenant_users.staff_service import StaffService
from app.modules.members.models import Member
from app.platform_.models import PlatformUser
from tests.core.notifications.test_smtp_email import FakeSMTP, _sent, smtp  # noqa: F401

SCHEMA = "tenant_test"
SLUG = "resetlink-sacco"
PASSWORD = "a-brand-new-password"


# Function loop: a redis connection can't outlive the test's own event loop.
@pytest_asyncio.fixture(loop_scope="function")
async def redis_client():  # noqa: ANN201
    client = aioredis.from_url(get_settings().redis_url)
    yield client
    await client.aclose()


@pytest.fixture(autouse=True)
async def _data(test_engine: AsyncEngine):  # noqa: ANN201
    async def wipe(s: AsyncSession) -> None:
        for statement in (
            "DELETE FROM tenant_test.notification_deliveries",
            "DELETE FROM tenant_test.notification_events",
            "DELETE FROM tenant_test.notification_preferences",
            "DELETE FROM platform.notification_deliveries",
            "DELETE FROM platform.notification_events",
            "DELETE FROM audit_log WHERE table_name IN ('tenant_users', 'members')",
            "DELETE FROM platform.audit_log WHERE table_name = 'platform_users'",
            "DELETE FROM tenant_users WHERE email LIKE 'resetlink-%'",
            "DELETE FROM members WHERE email LIKE 'resetlink-%'",
            "DELETE FROM platform.platform_users WHERE email LIKE 'resetlink-%'",
            "DELETE FROM platform.tenants WHERE slug = 'resetlink-sacco'",
        ):
            await s.execute(text(statement))

    maker = async_sessionmaker(test_engine)
    async with maker() as s:
        await _path(s)
        await wipe(s)
        await seed_default_templates(s)
        # Another test's leftover row may already own this schema name.
        await s.execute(
            text(
                "INSERT INTO platform.tenants (id, slug, schema_name, name, status, is_active, "
                "subscription_status, created_at, updated_at) SELECT gen_random_uuid(), :slug, :schema, 'Reset SACCO', "
                "'active', true, 'active', now(), now() WHERE NOT EXISTS "
                "(SELECT 1 FROM platform.tenants WHERE schema_name = :schema)"
            ),
            {"slug": SLUG, "schema": SCHEMA},
        )
        await s.commit()
    yield
    async with maker() as s:
        await _path(s)
        await wipe(s)
        await s.commit()


async def _path(s: AsyncSession) -> None:
    await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))


def _service(s: AsyncSession, kind: str, redis: Any) -> Any:
    if kind == "platform_user":
        s.sync_session.info["is_platform"] = True
        return PlatformAuthService(db=s, key_service=MagicMock(), redis=redis)
    cls = TenantAuthService if kind == "tenant_user" else MemberAuthService
    return cls(db=s, key_service=MagicMock(), redis=redis, tenant_slug=SLUG)


async def _account(engine: AsyncEngine, kind: str, **extra: Any) -> tuple[uuid.UUID, str]:
    email = f"resetlink-{uuid.uuid4().hex[:8]}@example.com"
    stamps = {"created_at": datetime.now(UTC), "updated_at": datetime.now(UTC)}
    row: Any
    if kind == "platform_user":
        row = PlatformUser(
            email=email, full_name="P", is_active=True, is_superuser=False,
            role="support", **stamps, **extra,
        )
    elif kind == "tenant_user":
        row = TenantUser(
            email=email, full_name="T", **{"is_active": True, "is_admin": False, **stamps, **extra}
        )
    else:
        row = Member(
            member_number=f"M-{uuid.uuid4().hex[:8]}", full_name="M", gender="female",
            date_of_birth=date(1990, 1, 1), status="active", email=email,
            **{"portal_enabled": True, **extra},
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        await _path(s)
        s.add(row)
        await s.commit()
        return row.id, email


async def _request(engine: AsyncEngine, kind: str, email: str, redis: Any) -> None:
    async with async_sessionmaker(engine)() as s:
        await _path(s)
        assert await _service(s, kind, redis).reset_request(email) is None
        await s.commit()


async def _confirm(engine: AsyncEngine, kind: str, token: str, redis: Any, password: str = PASSWORD) -> None:
    async with async_sessionmaker(engine)() as s:
        await _path(s)
        await _service(s, kind, redis).reset_confirm(token=token, new_password=password)
        await s.commit()


async def _dispatch(engine: AsyncEngine, kind: str) -> None:
    await _dispatch_for_schema(engine, "platform" if kind == "platform_user" else SCHEMA)


def _links(fake: type[FakeSMTP]) -> list[str]:
    return [
        re.search(r"https://\S+", message.get_content()).group(0)  # type: ignore[union-attr]
        for message, _, _ in _sent(fake)
    ]


def _token(link: str) -> str:
    return link.split("#token=")[1]


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("platform_user", "/platform/reset-password"),
        ("tenant_user", "/reset-password?tenant="),
        ("member", "/member/reset-password?tenant="),
    ],
)
async def test_link_resets_the_password_once(
    test_engine: AsyncEngine, smtp, redis_client, kind: str, path: str  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(test_engine, kind)
    await _request(test_engine, kind, email, redis_client)
    await _dispatch(test_engine, kind)
    (link,) = _links(smtp)
    assert link.startswith(f"https://portal.example.test{path}")
    assert "token" not in link.split("#")[0]  # fragment only
    token = _token(link)

    # A rejected password must not burn the link.
    with pytest.raises(HTTPException):
        await _confirm(test_engine, kind, token, redis_client, password="short")
    await _confirm(test_engine, kind, token, redis_client)
    with pytest.raises(HTTPException) as err:
        await _confirm(test_engine, kind, token, redis_client)
    assert err.value.status_code == 400

    model: Any = {"platform_user": PlatformUser, "tenant_user": TenantUser, "member": Member}[kind]
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        row = await s.get_one(model, user_id)
        assert verify_password(PASSWORD, row.hashed_password)


async def test_newer_request_invalidates_the_earlier_link(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    _, email = await _account(test_engine, "member")
    for _ in range(2):
        await _request(test_engine, "member", email, redis_client)
        await _dispatch(test_engine, "member")
    first, second = (_token(link) for link in _links(smtp))
    with pytest.raises(HTTPException):
        await _confirm(test_engine, "member", first, redis_client)
    await _confirm(test_engine, "member", second, redis_client)


async def test_link_expires_after_15_minutes(
    test_engine: AsyncEngine, smtp, redis_client, monkeypatch  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(test_engine, "member")
    await _request(test_engine, "member", email, redis_client)
    await _dispatch(test_engine, "member")
    token = _token(_links(smtp)[0])
    assert 890 <= await redis_client.ttl(f"iam:pwreset:link:member:{user_id}") <= 900
    now = reset_tokens.time.time()
    monkeypatch.setattr(reset_tokens.time, "time", lambda: now + 901)
    with pytest.raises(HTTPException, match="expired"):
        await _confirm(test_engine, "member", token, redis_client)


async def test_link_is_refused_when_single_use_cannot_be_checked(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    _, email = await _account(test_engine, "member")
    await _request(test_engine, "member", email, redis_client)
    await _dispatch(test_engine, "member")
    with pytest.raises(HTTPException) as err:
        await _confirm(test_engine, "member", _token(_links(smtp)[0]), None)
    assert err.value.status_code == 503


async def test_token_is_never_stored_or_logged(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(test_engine, "member")
    with capture_logs() as logs:
        await _request(test_engine, "member", email, redis_client)
        await _dispatch(test_engine, "member")
        token = _token(_links(smtp)[0])
        await _confirm(test_engine, "member", token, redis_client)
    async with async_sessionmaker(test_engine)() as s:
        dump = []
        for table in ("notification_events", "notification_deliveries", "audit_log", "outbox_events"):
            rows = await s.scalars(text(f"SELECT t::text FROM {SCHEMA}.{table} t"))  # noqa: S608
            dump += list(rows)
    signature = token.split(".")[1]
    haystack = f"{logs}{dump}"
    assert str(user_id) in haystack  # positive control: the records are there
    for secret in (token, signature, "#token=", "portal.example.test"):
        assert secret not in haystack


async def test_failed_send_stores_no_token(
    test_engine: AsyncEngine, smtp, redis_client, monkeypatch  # noqa: ANN001, F811
) -> None:
    seen: list[str] = []

    class Exploding(FakeSMTP):
        def send_message(self, message: Any, **_: Any) -> None:
            seen.append(message.get_content())
            raise OSError(message.get_content())

    monkeypatch.setattr("smtplib.SMTP", Exploding)
    _, email = await _account(test_engine, "member")
    with capture_logs() as logs:
        await _request(test_engine, "member", email, redis_client)
        await _dispatch(test_engine, "member")
    async with async_sessionmaker(test_engine)() as s:
        errors = list(await s.scalars(text(f"SELECT error_message FROM {SCHEMA}.notification_deliveries")))  # noqa: S608
    assert "#token=" in seen[0]
    assert errors == ["smtp OSError"]
    assert "#token=" not in str(logs)


async def test_publish_refuses_a_link_in_the_record(test_engine: AsyncEngine) -> None:
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        with pytest.raises(ValueError, match="reset_url"):
            await NotificationService(s).publish(
                event_code="password_reset", recipient_kind="member",
                recipient_user_id=uuid.uuid4(), context={"reset_url": "https://x"},
            )


async def test_unknown_and_known_accounts_look_the_same_and_requests_are_capped(
    test_engine: AsyncEngine, redis_client  # noqa: ANN001
) -> None:
    user_id, email = await _account(test_engine, "member")
    await _request(test_engine, "member", "resetlink-ghost@example.com", redis_client)
    for _ in range(8):
        await _request(test_engine, "member", email, redis_client)
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        events = list(await s.scalars(select(TenantNotificationEvent)))
    assert [e.recipient_user_id for e in events] == [user_id] * 5


@pytest.mark.parametrize("change", ["address", "disabled", "stale"])
async def test_no_link_when_the_account_no_longer_matches(
    test_engine: AsyncEngine, smtp, redis_client, change: str  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(test_engine, "tenant_user")
    await _request(test_engine, "tenant_user", email, redis_client)
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        user = await s.get_one(TenantUser, user_id)
        if change == "address":
            user.email = f"resetlink-new-{uuid.uuid4().hex[:6]}@example.com"
        elif change == "disabled":
            user.is_active = False
        else:
            await s.execute(
                text(f"UPDATE {SCHEMA}.notification_events SET created_at = :t"),  # noqa: S608
                {"t": datetime.now(UTC) - timedelta(hours=2)},
            )
        await s.commit()
    await _dispatch(test_engine, "tenant_user")
    assert _sent(smtp) == []


async def test_impersonation_shadow_never_gets_a_link(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(
        test_engine, "tenant_user", impersonation_id=uuid.uuid4(), is_admin=True
    )
    await _request(test_engine, "tenant_user", email, redis_client)
    await _dispatch(test_engine, "tenant_user")
    assert _sent(smtp) == []
    # Nor can a validly signed token set a password on one.
    token, jti = reset_tokens.make_reset_token(str(user_id), get_settings().app_secret_key)
    await redis_client.set(f"iam:pwreset:{jti}", "1", ex=60)
    with pytest.raises(HTTPException):
        await _confirm(test_engine, "tenant_user", token, redis_client)


async def test_link_is_sent_even_if_the_email_was_switched_off(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    """Covers preference rows saved before the channel became required."""
    user_id, email = await _account(test_engine, "member")
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        s.add(TenantNotificationPreference(
            recipient_kind="member", user_id=user_id,
            event_code="password_reset", channel="email", enabled=False,
        ))
        await s.commit()
    await _request(test_engine, "member", email, redis_client)
    await _dispatch(test_engine, "member")
    assert len(_links(smtp)) == 1


async def test_missing_builder_fails_closed(
    test_engine: AsyncEngine, smtp, redis_client, monkeypatch  # noqa: ANN001, F811
) -> None:
    monkeypatch.setattr(send_time, "_BUILDERS", {})
    _, email = await _account(test_engine, "member")
    await _request(test_engine, "member", email, redis_client)
    await _dispatch(test_engine, "member")
    assert _sent(smtp) == []


async def _enable(engine: AsyncEngine, member_id: uuid.UUID, redis: Any) -> str:
    async with async_sessionmaker(engine)() as s:
        await _path(s)
        code, _ = await _service(s, "member", redis).enable_access(member_id)
        await s.commit()
        return str(code)


@pytest.mark.parametrize("used", ["code", "link"])
async def test_staff_see_a_code_and_the_member_is_emailed_a_link_and_either_ends_both(
    test_engine: AsyncEngine, smtp, redis_client, used: str  # noqa: ANN001, F811
) -> None:
    member_id, email = await _account(test_engine, "member", portal_enabled=False)
    with capture_logs() as logs:
        code = await _enable(test_engine, member_id, redis_client)
        await _dispatch(test_engine, "member")
    ((message, _, recipients),) = _sent(smtp)
    assert recipients == [email]
    assert "online access" in message.get_content()
    assert 86390 <= await redis_client.ttl(f"iam:pwreset:link:member:{member_id}") <= 86400
    link = _token(_links(smtp)[0])
    assert code not in message.get_content()
    assert code not in str(logs)
    assert link not in str(logs)
    first, second = (code, link) if used == "code" else (link, code)
    await _confirm(test_engine, "member", first, redis_client)
    # Otherwise staff could still change the password the member just chose.
    with pytest.raises(HTTPException) as err:
        await _confirm(test_engine, "member", second, redis_client)
    assert err.value.status_code == 400


async def test_a_new_member_code_cancels_the_earlier_one(
    test_engine: AsyncEngine, redis_client  # noqa: ANN001
) -> None:
    member_id, _ = await _account(test_engine, "member")
    old = await _enable(test_engine, member_id, redis_client)
    new = await _enable(test_engine, member_id, redis_client)
    with pytest.raises(HTTPException):
        await _confirm(test_engine, "member", old, redis_client)
    await _confirm(test_engine, "member", new, redis_client)


@pytest.mark.parametrize("new", [True, False])
async def test_link_sent_for_an_admin_works_once_for_24_hours(
    test_engine: AsyncEngine, smtp, redis_client, new: bool  # noqa: ANN001, F811
) -> None:
    user_id, email = await _account(
        test_engine, "tenant_user", hashed_password=None if new else "old-hash"
    )
    async with async_sessionmaker(test_engine)() as s:
        await _path(s)
        await StaffService(s).email_password_link(user_id=user_id)
        await s.commit()
    await _dispatch(test_engine, "tenant_user")
    ((message, _, recipients),) = _sent(smtp)
    assert recipients == [email]
    assert ("account was created for you" in message.get_content()) is new
    assert "24 hours" in message.get_content()
    ttl = await redis_client.ttl(f"iam:pwreset:link:tenant_user:{user_id}")
    assert 86390 <= ttl <= 86400
    token = _token(_links(smtp)[0])
    await _confirm(test_engine, "tenant_user", token, redis_client)
    with pytest.raises(HTTPException):
        await _confirm(test_engine, "tenant_user", token, redis_client)


async def test_someone_whose_first_link_expired_can_ask_for_another(
    test_engine: AsyncEngine, smtp, redis_client  # noqa: ANN001, F811
) -> None:
    _, email = await _account(test_engine, "tenant_user", hashed_password=None)
    await _request(test_engine, "tenant_user", email, redis_client)
    await _dispatch(test_engine, "tenant_user")
    await _confirm(test_engine, "tenant_user", _token(_links(smtp)[0]), redis_client)


def test_worker_loads_the_link_builder() -> None:
    from app.workers.celery_app import celery_app

    assert "app.modules.iam.reset_links" in celery_app.conf.include
    for code in ("password_reset", "staff_set_password", "member_set_password"):
        assert code in send_time.REQUIRED
        assert send_time._BUILDERS[code] is build_reset_link
    assert dispatcher.build_send_time_context is send_time.build


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://portal.example.com/", True),
        ("http://localhost:3000", True),
        ("http://portal.example.com", False),
        ("http://localhost.evil.test", False),
        ("https://portal.example.com/?next=x", False),
        ("portal.example.com", False),
    ],
)
def test_portal_base_url_must_be_https(monkeypatch, url: str, ok: bool) -> None:  # noqa: ANN001
    monkeypatch.setenv("PORTAL_BASE_URL", url)
    if ok:
        assert Settings(_env_file=None).portal_base_url == url.rstrip("/")
    else:
        with pytest.raises(ValidationError):
            Settings(_env_file=None)
