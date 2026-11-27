"""Celery beats for the exports module.

process_export_queue (60s): per active tenant schema, claim the oldest queued
exports (FOR UPDATE SKIP LOCKED) and run them through MemberExportService.
expire_old_exports (daily): null the bytes of ready exports past retention.

Mirrors app/core/notifications/beat.py: one engine per run, per-schema failure
isolation, SET LOCAL search_path per session.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.modules.exports.models import MemberExport
from app.modules.exports.service import MemberExportService
from app.workers.celery_app import celery_app

_log = structlog.get_logger(__name__)
_SCHEMA_RE = re.compile(r"^tenant_[a-z0-9_]{1,40}$")
_BATCH = 20


async def _schemas(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT schema_name FROM platform.tenants WHERE is_active = true")
        )
        return [row[0] for row in result.fetchall() if _SCHEMA_RE.match(row[0])]


async def _process_for_schema(engine: AsyncEngine, schema: str) -> int:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text(f"SET LOCAL search_path TO {schema}, platform"))  # noqa: S608
        ids = (
            await session.execute(
                select(MemberExport.id)
                .where(MemberExport.status == "queued")
                .order_by(MemberExport.created_at)
                .limit(_BATCH)
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()
    processed = 0
    for export_id in ids:
        async with factory() as session:
            await session.execute(text(f"SET LOCAL search_path TO {schema}, platform"))  # noqa: S608
            await MemberExportService(session).process_one(export_id)
            processed += 1
    return processed


async def _expire_for_schema(engine: AsyncEngine, schema: str) -> int:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text(f"SET LOCAL search_path TO {schema}, platform"))  # noqa: S608
        return await MemberExportService(session).expire_due()


async def _run_all(job: Callable[[AsyncEngine, str], Awaitable[int]]) -> dict[str, int]:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    try:
        total = 0
        for schema in await _schemas(engine):
            try:
                total += await job(engine, schema)
            except Exception:  # noqa: BLE001 — isolate per-schema failures
                _log.exception("export_beat_schema_failed", schema=schema)
        return {"processed": total}
    finally:
        await engine.dispose()


@celery_app.task(name="app.modules.exports.beat.process_export_queue")  # type: ignore[misc]
def process_export_queue() -> dict[str, int]:
    return asyncio.run(_run_all(_process_for_schema))


@celery_app.task(name="app.modules.exports.beat.expire_old_exports")  # type: ignore[misc]
def expire_old_exports() -> dict[str, int]:
    return asyncio.run(_run_all(_expire_for_schema))
