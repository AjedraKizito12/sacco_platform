"""MemberExportService — orchestrates the export lifecycle.

request() enqueues (idempotent on idempotency_key, audited). process_one()
claims a queued row, aggregates via reporting's MemberStatementService, renders,
stores, and publishes a ready/failed notification — failure is a first-class
outcome, never an unhandled raise. cancel() is queued-only. expire_due() nulls
the bytes of ready rows past their retention window.

Cross-module reads go only through reporting's service interface. All DB writes
happen on the caller's session; the beat (Task 6) owns the transaction boundary
in production, and each method here commits its own unit of work.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from datetime import date as _date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import TenantAuditService
from app.core.notifications.service import NotificationService
from app.modules.exports.constants import RETENTION_DAYS
from app.modules.exports.models import MemberExport
from app.modules.exports.renderers import render_export
from app.modules.exports.storage import ExportStorage, PostgresExportStorage


class ExportStateError(Exception):
    """Raised when an operation is attempted on an export in the wrong state."""


class ExportNotFound(Exception):
    """Raised when an export id does not resolve."""


class MemberExportService:
    def __init__(
        self, session: AsyncSession, storage: ExportStorage | None = None
    ) -> None:
        self._session = session
        self._storage = storage or PostgresExportStorage()

    async def get(self, export_id: uuid.UUID) -> MemberExport | None:
        return await self._session.get(MemberExport, export_id)

    async def request(
        self,
        *,
        member_id: uuid.UUID,
        requested_by_type: str,
        requested_by_id: uuid.UUID,
        export_type: str,
        format: str,
        from_date: _date | None,
        to_date: _date | None,
        idempotency_key: str,
    ) -> MemberExport:
        existing = (
            await self._session.execute(
                select(MemberExport).where(
                    MemberExport.idempotency_key == idempotency_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        filters: dict[str, Any] = {}
        if from_date:
            filters["from_date"] = from_date.isoformat()
        if to_date:
            filters["to_date"] = to_date.isoformat()

        exp = MemberExport(
            member_id=member_id,
            requested_by_type=requested_by_type,
            requested_by_id=requested_by_id,
            export_type=export_type,
            format=format,
            filters=filters,
            status="queued",
            idempotency_key=idempotency_key,
        )
        self._session.add(exp)
        await self._session.flush()
        await TenantAuditService(self._session).record(
            table_name="member_exports",
            record_id=exp.id,
            operation="create",
            actor_type=requested_by_type,
            actor_id=requested_by_id,
            after_state={
                "export_type": export_type,
                "format": format,
                "member_id": str(member_id),
            },
        )
        await self._session.commit()
        return exp

    async def process_one(self, export_id: uuid.UUID) -> MemberExport:
        from app.modules.members.models import Member
        from app.modules.reporting.services.member_statement import (
            MemberStatementService,
        )

        exp = await self.get(export_id)
        if exp is None:
            raise ExportNotFound(str(export_id))
        if exp.status != "queued":
            return exp  # already claimed / cancelled / terminal

        exp.status = "processing"
        exp.started_at = datetime.now(UTC)
        await self._session.flush()
        try:
            member = await self._session.get(Member, exp.member_id)
            if member is None:
                raise ValueError("member not found")
            fd = (
                _date.fromisoformat(exp.filters["from_date"])
                if exp.filters.get("from_date")
                else None
            )
            td = (
                _date.fromisoformat(exp.filters["to_date"])
                if exp.filters.get("to_date")
                else None
            )
            context = await MemberStatementService(self._session).build_context(
                member, from_date=fd, to_date=td
            )
            email = getattr(member, "email", None) or "the member"
            watermark = (
                f"Confidential — issued to {email} on {datetime.now(UTC):%Y-%m-%d}"
            )
            data, file_name, _mime = render_export(
                export_type=exp.export_type,
                format=exp.format,
                context=context,
                watermark=watermark,
            )
            self._storage.store(exp, data)
            exp.file_name = file_name
            exp.status = "ready"
            exp.completed_at = datetime.now(UTC)
            exp.available_until = exp.completed_at + timedelta(days=RETENTION_DAYS)
            await self._notify(exp, "member_export_ready")
        except Exception as e:  # noqa: BLE001 — failure is a first-class outcome
            exp.status = "failed"
            exp.failure_reason = str(e)[:500]
            exp.completed_at = datetime.now(UTC)
            await self._notify(exp, "member_export_failed")
        await self._session.commit()
        return exp

    async def cancel(self, export_id: uuid.UUID) -> MemberExport:
        exp = await self.get(export_id)
        if exp is None:
            raise ExportNotFound(str(export_id))
        if exp.status != "queued":
            raise ExportStateError(f"cannot cancel export in status {exp.status}")
        exp.status = "cancelled"
        exp.completed_at = datetime.now(UTC)
        await self._session.commit()
        return exp

    async def expire_due(self, now: datetime | None = None) -> int:
        cutoff = now or datetime.now(UTC)
        rows = (
            await self._session.execute(
                select(MemberExport).where(
                    MemberExport.status == "ready",
                    MemberExport.available_until < cutoff,
                )
            )
        ).scalars().all()
        for exp in rows:
            exp.status = "expired"
            self._storage.clear(exp)
        await self._session.commit()
        return len(rows)

    async def _notify(self, exp: MemberExport, code: str) -> None:
        kind = "member" if exp.requested_by_type == "member" else "tenant_user"
        await NotificationService(self._session).publish(
            event_code=code,
            recipient_kind=kind,
            recipient_user_id=exp.requested_by_id,
            context={
                "export_type": exp.export_type,
                "export_id": str(exp.id),
                "status_path": f"/exports/{exp.id}",
            },
            dedupe_key=f"{code}:{exp.id}",
        )
