"""The SACCO's side of support access: its admin approves, rejects or ends it.

Runs in the SACCO's own tenant session. The platform tables it touches are
schema-qualified, and every query is limited to ``tenant_id``. Each decision
is written to the SACCO's audit log as well as the platform's.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import TenantAuditService
from app.modules.iam.tenant_users.models import TenantUser
from app.platform_.impersonations.exceptions import (
    SupportRequestClosed,
    SupportRequestNotFound,
)
from app.platform_.impersonations.models import SupportAccessRequest, SupportImpersonation
from app.platform_.impersonations.service import ImpersonationService
from app.platform_.models import PlatformUser


class SaccoSupportAccessService:
    def __init__(self, session: AsyncSession, tenant_id: uuid.UUID) -> None:
        self._db = session
        self._tenant_id = tenant_id

    async def open_requests(self) -> list[tuple[SupportAccessRequest, PlatformUser]]:
        rows = await self._db.execute(
            select(SupportAccessRequest, PlatformUser)
            .join(PlatformUser, PlatformUser.id == SupportAccessRequest.platform_user_id)
            .where(
                SupportAccessRequest.tenant_id == self._tenant_id,
                SupportAccessRequest.status == "pending",
                SupportAccessRequest.expires_at > func.now(),
            )
            .order_by(SupportAccessRequest.requested_at)
        )
        return [(r, u) for r, u in rows.all()]

    async def live_sessions(self) -> list[tuple[SupportImpersonation, PlatformUser]]:
        rows = await self._db.execute(
            select(SupportImpersonation, PlatformUser)
            .join(PlatformUser, PlatformUser.id == SupportImpersonation.platform_user_id)
            .where(
                SupportImpersonation.tenant_id == self._tenant_id,
                SupportImpersonation.ended_at.is_(None),
                SupportImpersonation.revoked_at.is_(None),
                SupportImpersonation.expires_at > func.now(),
            )
            .order_by(SupportImpersonation.started_at)
        )
        return [(s, u) for s, u in rows.all()]

    async def approve(self, request_id: uuid.UUID, admin: TenantUser) -> SupportAccessRequest:
        """Grant view-only access; the time limit starts now."""
        request = await self._decide(request_id, admin, "approved")
        now = datetime.now(UTC)
        access = SupportImpersonation(
            platform_user_id=request.platform_user_id,
            tenant_id=request.tenant_id,
            reason=request.reason,
            started_at=now,
            expires_at=ImpersonationService.compute_expires_at(started_at=now),
            created_at=now,
            updated_at=now,
        )
        self._db.add(access)
        await self._db.flush()
        request.impersonation_id = access.id
        return request

    async def reject(self, request_id: uuid.UUID, admin: TenantUser) -> SupportAccessRequest:
        return await self._decide(request_id, admin, "rejected")

    async def end(self, impersonation_id: uuid.UUID, admin: TenantUser) -> None:
        access = await self._db.scalar(
            select(SupportImpersonation).where(
                SupportImpersonation.id == impersonation_id,
                SupportImpersonation.tenant_id == self._tenant_id,
            )
        )
        if access is None:
            raise SupportRequestNotFound("Support access not found")
        # revoked_by points at platform_users, so it stays empty here: the
        # audit rows say which SACCO admin ended it.
        await ImpersonationService(self._db).revoke(
            impersonation_id=impersonation_id, revoked_by=None
        )
        await self._audit(access.id, admin, "support_access_ended", access.reason)

    async def _decide(
        self, request_id: uuid.UUID, admin: TenantUser, status: str
    ) -> SupportAccessRequest:
        request = await self._db.scalar(
            select(SupportAccessRequest)
            .where(
                SupportAccessRequest.id == request_id,
                SupportAccessRequest.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if request is None:
            raise SupportRequestNotFound("Support access request not found")
        now = datetime.now(UTC)
        if request.status != "pending" or request.expires_at <= now:
            raise SupportRequestClosed("This request is no longer waiting for a decision")
        request.status = status
        request.decided_at = now
        request.decided_by_tenant_user_id = admin.id
        await self._audit(request.id, admin, f"support_access_{status}", request.reason)
        return request

    async def _audit(
        self, record_id: uuid.UUID, admin: TenantUser, operation: str, reason: str
    ) -> None:
        await TenantAuditService(self._db).record(
            table_name="support_access",
            record_id=record_id,
            operation=operation,
            actor_type="tenant_user",
            actor_id=admin.id,
            actor_label=admin.email,
            after_state={"reason": reason},
        )
