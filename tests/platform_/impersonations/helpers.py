"""Grant support access the only way it can be granted: a SACCO admin approves."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.iam.tenant_users.models import TenantUser
from app.platform_.impersonations.sacco_service import SaccoSupportAccessService
from app.platform_.impersonations.service import ImpersonationService

REASON = "Investigating member balance issue reported by ops"


async def seed_sacco_admin(factory: async_sessionmaker[AsyncSession]) -> TenantUser:
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO tenant_test, platform"))
        admin = TenantUser(
            email=f"admin-{uuid.uuid4().hex[:6]}@test.example",
            full_name="SACCO Admin", is_active=True, is_admin=True,
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        )
        s.add(admin)
    return admin


async def grant_support_access(
    factory: async_sessionmaker[AsyncSession],
    platform_user_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> uuid.UUID:
    """Request and approve. Returns the impersonation id."""
    admin = await seed_sacco_admin(factory)
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO platform"))
        s.sync_session.info["is_platform"] = True
        request = await ImpersonationService(s).request(
            platform_user_id=platform_user_id, tenant_id=tenant_id, reason=REASON
        )
    async with factory() as s, s.begin():
        await s.execute(text("SET LOCAL search_path TO tenant_test, platform"))
        granted = await SaccoSupportAccessService(s, tenant_id).approve(request.id, admin)
    assert granted.impersonation_id is not None
    return granted.impersonation_id
