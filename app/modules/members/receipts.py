"""Receipt consumer: posted money movements -> member receipt notifications.

Reads LoanRepaymentPosted / SavingsDepositPosted / SavingsWithdrawalPosted from
the tenant outbox, i.e. strictly after the money transaction has committed, so
nothing here can block or roll back a payment. Everything it needs about the
loan/account travels in the payload (no credit/savings model imports).

Fees, share purchases and system-generated savings movements have no receipt.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.workers.celery_app import celery_app

_log = structlog.get_logger(__name__)
_SCHEMA_RE = re.compile(r"^tenant_[a-z0-9_]{1,40}$")
_CONSUMER_NAME = "notifications.receipt_consumer"
_BATCH = 200
_CURRENCY = "UGX"  # single currency per tenant in v1; no per-tenant setting exists yet

# outbox event type -> (notification code, payload key of the money row's id)
_RECEIPTS: dict[str, tuple[str, str]] = {
    "LoanRepaymentPosted": ("loan_repayment_receipt", "repayment_id"),
    "SavingsDepositPosted": ("savings_deposit_receipt", "transaction_id"),
    "SavingsWithdrawalPosted": ("savings_withdrawal_receipt", "transaction_id"),
}


def _fetch_sql(schema: str) -> str:
    types = ", ".join(f"'{t}'" for t in _RECEIPTS)
    # The member_id filter matters: LoanRepaymentPosted rows written before
    # receipts existed lack the key and are still in the outbox. Without it the
    # first run would issue receipts for months of old repayments.
    return (
        f"SELECT id, event_type, payload, occurred_at FROM {schema}.outbox_events "  # noqa: S608
        f"WHERE event_type IN ({types}) "
        f"AND jsonb_exists(payload, 'member_id') "
        f"AND id NOT IN ("
        f"    SELECT event_id FROM {schema}.processed_events "
        f"    WHERE consumer_name = '{_CONSUMER_NAME}'"
        f") ORDER BY occurred_at LIMIT {_BATCH}"
    )


def _format_amount(raw: str) -> str:
    amount = Decimal(raw)
    return f"{amount:,.0f}" if amount == amount.to_integral_value() else f"{amount:,.2f}"


async def _publish_receipt(
    session: AsyncSession,
    *,
    sacco_name: str,
    event_type: str,
    payload: dict[str, Any],
    occurred_at: datetime,
) -> None:
    from app.core.notifications.service import NotificationService  # noqa: PLC0415
    from app.modules.members.models import Member  # noqa: PLC0415

    member = await session.get(Member, uuid.UUID(payload["member_id"]))
    if member is None:
        return
    code, id_key = _RECEIPTS[event_type]
    source_id = payload[id_key]
    context = {
        "sacco_name": sacco_name,
        "amount": _format_amount(payload["amount"]),
        "currency": _CURRENCY,
        "posted_at": occurred_at.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC"),
        "receipt_number": source_id.replace("-", "")[:10].upper(),
    }
    for key in ("loan_ending", "product_name"):
        if key in payload:
            context[key] = payload[key]
    await NotificationService(session).publish(
        event_code=code,
        recipient_kind="member",
        recipient_user_id=member.id,
        recipient_email=member.email or None,
        context=context,
        # No address on file: in-app receipt only, not a failed email.
        channels=None if member.email else ["in_app"],
        dedupe_key=f"{code}:{source_id}",
    )


async def _consume_for_tenant(engine: AsyncEngine, schema: str) -> int:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    processed = 0
    async with factory() as session:
        await session.execute(text(f"SET LOCAL search_path TO {schema}, platform"))  # noqa: S608
        rows = list((await session.execute(text(_fetch_sql(schema)))).all())
        if not rows:
            return 0
        sacco_name = await session.scalar(
            text("SELECT name FROM platform.tenants WHERE schema_name = :s"), {"s": schema}
        ) or "Your SACCO"
        for event_id, event_type, payload, occurred_at in rows:
            try:
                async with session.begin_nested():
                    await _publish_receipt(
                        session,
                        sacco_name=sacco_name,
                        event_type=event_type,
                        payload=payload,
                        occurred_at=occurred_at,
                    )
                    await session.execute(
                        text(
                            f"INSERT INTO {schema}.processed_events "  # noqa: S608
                            "(event_id, consumer_name, processed_at) "
                            "VALUES (:eid, :cn, now())"
                        ),
                        {"eid": event_id, "cn": _CONSUMER_NAME},
                    )
                    processed += 1
            except Exception as exc:
                # Type only: DB errors quote bound values (address, amount).
                _log.error(
                    "notifications.receipt_consumer.event_error",
                    event_id=str(event_id),
                    schema=schema,
                    error=type(exc).__name__,
                )
        await session.commit()
    return processed


async def _run() -> dict[str, int]:
    engine = create_async_engine(get_settings().database_url)
    totals: dict[str, int] = {}
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT schema_name FROM platform.tenants WHERE is_active = true")
            )
            schemas = [row[0] for row in result.fetchall()]
        for schema in schemas:
            if not _SCHEMA_RE.match(schema):
                continue
            try:
                count = await _consume_for_tenant(engine, schema)
                if count:
                    totals[schema] = count
            except Exception as exc:
                _log.warning(
                    "notifications.receipt_consumer.schema_failed",
                    schema=schema,
                    error=type(exc).__name__,
                )
    finally:
        await engine.dispose()
    return totals


@celery_app.task(name="app.modules.members.receipts.consume_receipt_events")  # type: ignore[misc]
def consume_receipt_events() -> dict[str, int]:
    """Every minute: derive member receipts from posted money movements."""
    return asyncio.run(_run())
