"""What a staff member may do right now, read from the tenant schema.

Never cached: a role change must count on the person's next request.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, or_, select

from app.modules.iam.permissions import ADMIN_ONLY, ADMIN_PERMISSIONS, ALL
from app.modules.iam.roles.models import StaffRolePermission, StaffUserRole
from app.modules.iam.tenant_users.models import TenantUser

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


async def permissions_of(session: AsyncSession, user: TenantUser) -> frozenset[str]:
    """Everything the person's roles allow, plus the Admin set for an admin."""
    from_roles = await session.scalars(
        select(StaffRolePermission.permission)
        .join(StaffUserRole, StaffUserRole.role_id == StaffRolePermission.role_id)
        .where(StaffUserRole.user_id == user.id)
    )
    # A key this version no longer knows, or one only an admin may hold, counts for nothing.
    held = (frozenset(from_roles) & ALL) - ADMIN_ONLY
    return held | ADMIN_PERMISSIONS if user.is_admin else held


async def permissions_of_id(session: AsyncSession, user_id: uuid.UUID) -> frozenset[str]:
    """As ``permissions_of``; nothing at all for an unknown or inactive person."""
    user = await session.get(TenantUser, user_id)
    if user is None or not user.is_active:
        return frozenset()
    return await permissions_of(session, user)


async def staff_who_can(session: AsyncSession, permission: str) -> list[TenantUser]:
    """Active staff holding ``permission``. Support-access accounts are left out."""
    holders = (
        select(StaffUserRole.user_id)
        .join(StaffRolePermission, StaffRolePermission.role_id == StaffUserRole.role_id)
        .where(StaffRolePermission.permission == permission)
    )
    allowed: ColumnElement[bool] = TenantUser.id.in_(holders)
    if permission in ADMIN_PERMISSIONS:
        allowed = or_(allowed, TenantUser.is_admin.is_(True))
    return list(
        await session.scalars(
            select(TenantUser).where(
                allowed, TenantUser.is_active.is_(True), TenantUser.impersonation_id.is_(None)
            )
        )
    )
