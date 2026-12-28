"""SMTP provider, allow-list and start-at cutoff. smtplib is always faked."""
from __future__ import annotations

import smtplib
import ssl
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.notifications.beat import _dispatch_for_schema
from app.core.notifications.models import TenantNotificationDelivery, TenantNotificationEvent
from app.core.notifications.providers.smtp import EmailSendError, SMTPEmailProvider
from app.core.notifications.seed_templates import seed_default_templates
from app.core.notifications.service import NotificationService

SCHEMA = "tenant_test"
SMTP_ENV = {
    "NOTIFY_EMAIL_PROVIDER": "smtp",
    "SMTP_HOST": "smtp.example.test",
    "SMTP_USERNAME": "emailapikey",
    "SMTP_PASSWORD": "fake-smtp-password",
    "EMAIL_FROM": "no-reply@example.test",
    "PORTAL_BASE_URL": "https://portal.example.test",
    "NOTIFY_EMAIL_START_AT": "2020-01-01T00:00:00+00:00",
}


class FakeSMTP:
    calls: list[tuple[str, Any]] = []
    fail_with: Exception | None = None

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.calls.append(("connect", (type(self).__name__, host, port, kwargs)))

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *_: object) -> None:
        self.calls.append(("quit", None))

    def starttls(self, *, context: ssl.SSLContext) -> None:
        self.calls.append(("starttls", context))

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", (user, password)))

    def send_message(self, message: Any, *, from_addr: str, to_addrs: list[str]) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.calls.append(("send", (message, from_addr, to_addrs)))


class FakeSMTPSSL(FakeSMTP):
    pass


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    for key, value in SMTP_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(FakeSMTP, "calls", [])
    monkeypatch.setattr(FakeSMTP, "fail_with", None)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    get_settings.cache_clear()
    yield FakeSMTP
    monkeypatch.undo()
    get_settings.cache_clear()


def _sent(fake: type[FakeSMTP]) -> list[Any]:
    return [v for name, v in fake.calls if name == "send"]


# ── Provider ──────────────────────────────────────────────────────────────────


async def test_starttls_is_verified_and_precedes_login(smtp) -> None:  # noqa: ANN001
    message_id = await SMTPEmailProvider().send(
        to="ada@example.test", subject="Hi\nBcc: x@evil.test", text="Body", html="<p>Body</p>"
    )
    assert [name for name, _ in smtp.calls] == ["connect", "starttls", "login", "send", "quit"]
    _, host, port, kwargs = smtp.calls[0][1]
    assert (host, port) == ("smtp.example.test", 587)
    assert kwargs["timeout"] == 10.0
    context = smtp.calls[1][1]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    message, from_addr, to_addrs = _sent(smtp)[0]
    assert (from_addr, to_addrs) == ("no-reply@example.test", ["ada@example.test"])
    assert message["Bcc"] is None  # newline in a subject can't add a header
    assert message.get_body(("plain",)).get_content().strip() == "Body"
    assert message_id == message["Message-ID"]


async def test_port_465_uses_implicit_tls(smtp, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("SMTP_PORT", "465")
    get_settings.cache_clear()
    await SMTPEmailProvider().send(to="a@example.test", subject="s", text="t", html=None)
    kind, _, port, kwargs = smtp.calls[0][1]
    assert (kind, port) == ("FakeSMTPSSL", 465)
    assert kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    assert "starttls" not in [name for name, _ in smtp.calls]


async def test_send_error_hides_recipient(smtp, monkeypatch) -> None:  # noqa: ANN001
    refused = smtplib.SMTPRecipientsRefused({"ada@example.test": (550, b"no such user")})
    monkeypatch.setattr(FakeSMTP, "fail_with", refused)
    with pytest.raises(EmailSendError) as err:
        await SMTPEmailProvider().send(to="ada@example.test", subject="s", text="t", html=None)
    assert "ada@" not in str(err.value)
    assert "SMTPRecipientsRefused" in str(err.value)


# ── Settings ──────────────────────────────────────────────────────────────────


def test_smtp_requires_complete_settings_without_leaking_password(smtp, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.delenv("EMAIL_FROM")
    monkeypatch.delenv("NOTIFY_EMAIL_START_AT")
    with pytest.raises(ValidationError) as err:
        Settings(_env_file=None)
    assert "EMAIL_FROM" in str(err.value)
    assert "NOTIFY_EMAIL_START_AT" in str(err.value)
    assert "fake-smtp-password" not in str(err.value)


def test_smtp_password_is_masked_in_repr(smtp) -> None:  # noqa: ANN001
    assert "fake-smtp-password" not in repr(Settings(_env_file=None))


def test_unknown_event_code_in_allow_list_is_rejected(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("NOTIFY_EMAIL_EVENT_CODES", '["loan_repayment_reciept"]')
    with pytest.raises(ValidationError, match="loan_repayment_reciept"):
        Settings(_env_file=None)


# ── Dispatch ──────────────────────────────────────────────────────────────────


@pytest.fixture
async def factory(test_engine: AsyncEngine):  # noqa: ANN201
    maker = async_sessionmaker(test_engine, expire_on_commit=False)
    async with maker() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        await seed_default_templates(s)
        await s.commit()
    yield maker
    async with maker() as s:
        await s.execute(text(f"DELETE FROM {SCHEMA}.notification_deliveries"))  # noqa: S608
        await s.execute(text(f"DELETE FROM {SCHEMA}.notification_events"))  # noqa: S608
        await s.commit()


async def _publish(maker: async_sessionmaker, code: str, context: dict[str, str]) -> uuid.UUID:
    async with maker() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        event = await NotificationService(s).publish(
            event_code=code,
            recipient_kind="member",
            recipient_user_id=uuid.uuid4(),
            recipient_email="ada@example.test",
            context=context,
        )
        await s.commit()
        return event.id


async def _state(maker: async_sessionmaker, event_id: uuid.UUID) -> tuple[str, list[Any]]:
    async with maker() as s:
        await s.execute(text(f"SET LOCAL search_path TO {SCHEMA}, platform"))
        event = await s.get(TenantNotificationEvent, event_id)
        rows = await s.scalars(
            select(TenantNotificationDelivery).where(
                TenantNotificationDelivery.notification_event_id == event_id
            )
        )
        assert event is not None
        return event.status, list(rows)


DEPOSIT = {
    "sacco_name": "Pearl SACCO", "amount": "50,000", "currency": "UGX",
    "posted_at": "28 Dec 2026, 10:08 UTC", "receipt_number": "ABC", "product_name": "Regular",
}


async def test_allow_listed_code_is_emailed(smtp, factory, test_engine) -> None:  # noqa: ANN001
    event_id = await _publish(factory, "savings_deposit_receipt", DEPOSIT)
    await _dispatch_for_schema(test_engine, SCHEMA)
    status, deliveries = await _state(factory, event_id)
    assert status == "sent"
    assert [(d.provider, d.status) for d in deliveries] == [("smtp", "sent")]
    message = _sent(smtp)[0][0]
    assert message["Subject"] == "Receipt: savings deposit of UGX 50,000"
    assert "Pearl SACCO received your savings deposit." in message.get_content()


async def test_other_codes_stay_in_app_only(smtp, factory, test_engine) -> None:  # noqa: ANN001
    event_id = await _publish(factory, "system_announcement", {"title": "T", "body": "B"})
    await _dispatch_for_schema(test_engine, SCHEMA)
    status, deliveries = await _state(factory, event_id)
    assert (status, deliveries, _sent(smtp)) == ("sent", [], [])


async def test_backlog_from_before_start_at_is_never_emailed(
    smtp, factory, test_engine, monkeypatch  # noqa: ANN001
) -> None:
    event_id = await _publish(factory, "savings_deposit_receipt", DEPOSIT)
    monkeypatch.setenv(
        "NOTIFY_EMAIL_START_AT", (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    )
    get_settings.cache_clear()
    await _dispatch_for_schema(test_engine, SCHEMA)
    status, deliveries = await _state(factory, event_id)
    assert (status, deliveries, _sent(smtp)) == ("sent", [], [])


async def test_smtp_failure_is_recorded_without_address(
    smtp, factory, test_engine, monkeypatch  # noqa: ANN001
) -> None:
    monkeypatch.setattr(FakeSMTP, "fail_with", smtplib.SMTPServerDisconnected("ada@example.test"))
    event_id = await _publish(factory, "savings_deposit_receipt", DEPOSIT)
    await _dispatch_for_schema(test_engine, SCHEMA)
    status, deliveries = await _state(factory, event_id)
    assert status == "partial"
    assert [d.status for d in deliveries] == ["failed"]
    assert "ada@" not in deliveries[0].error_message


async def test_each_send_is_committed_before_the_next(
    smtp, factory, test_engine, monkeypatch  # noqa: ANN001
) -> None:
    """A crash mid-batch must not roll back (and so re-send) earlier emails."""
    first = await _publish(factory, "savings_deposit_receipt", DEPOSIT)
    second = await _publish(factory, "savings_deposit_receipt", DEPOSIT)
    from app.core.notifications import dispatcher

    real = dispatcher.dispatch_event

    async def crash_on_second(session: Any, event: Any) -> str:
        if event.id == second:
            raise RuntimeError("worker died")
        return await real(session, event)

    monkeypatch.setattr(dispatcher, "dispatch_event", crash_on_second)
    with pytest.raises(RuntimeError):
        await _dispatch_for_schema(test_engine, SCHEMA)
    assert (await _state(factory, first))[0] == "sent"
    assert (await _state(factory, second))[0] == "queued"
