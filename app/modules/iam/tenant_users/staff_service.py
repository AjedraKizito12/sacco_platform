"""StaffService: a SACCO's own staff accounts (tenant_users).

Runs in a tenant-schema session. Two callers:
  * the SACCO admin, through /staff (every staff account);
  * platform admins, through /platform/tenants/{id}/users with
    ``admins_only=True`` (they may set up or restore the SACCO's admin and
    nothing else).

Impersonation shadow rows are never returned or changed. Audit rows come from
AuditableMixin on TenantUser. People set their own password through a link
emailed only to them; no caller ever receives a link or code.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError

from app.modules.iam.permissions import PermissionDenied
from app.modules.iam.reset_links import queue_password_link
from app.modules.iam.sessions.models import TenantSession
from app.modules.iam.sessions.service import SessionService
from app.modules.iam.tenant_users.models import TenantUser

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class StaffConflict(Exception):
    """Raised when a tenant_user with the requested email already exists."""


class StaffNotFound(Exception):
    """Raised when the account does not exist or is out of the caller's scope."""


class StaffInactive(Exception):
    """Raised when a password link is asked for an account that can't sign in."""


class LastAdminError(Exception):
    """Raised when a change would leave the SACCO without an active admin."""


class StaffService:
    def __init__(
        self,
        session: AsyncSession,
        redis: Any | None = None,
        *,
        admins_only: bool = False,
    ) -> None:
        self._db = session
        self._redis = redis
        self._admins_only = admins_only

    def _visible(self) -> Select[tuple[TenantUser]]:
        q = select(TenantUser).where(TenantUser.impersonation_id.is_(None))
        if self._admins_only:
            q = q.where(TenantUser.is_admin.is_(True))
        return q

    async def list_users(self) -> list[TenantUser]:
        q = self._visible().order_by(TenantUser.email)
        return list((await self._db.execute(q)).scalars().all())

    async def get_user(self, user_id: uuid.UUID) -> TenantUser:
        row = await self._db.scalar(self._visible().where(TenantUser.id == user_id))
        if row is None:
            raise StaffNotFound("Staff user not found")
        return row

    async def create_user(
        self,
        *,
        email: str,
        full_name: str,
        is_admin: bool,
    ) -> TenantUser:
        """Create a staff account and email the person their password link.

        Raises:
            StaffConflict: a tenant_user with this email already exists.
        """
        now = datetime.now(UTC)
        user = TenantUser(
            email=email,
            full_name=full_name,
            is_active=True,
            is_admin=is_admin,
            hashed_password=None,
            created_at=now,
            updated_at=now,
        )
        self._db.add(user)
        try:
            await self._db.flush()
        except IntegrityError as exc:
            await self._db.rollback()
            raise StaffConflict(
                f"A tenant user with email {email!r} already exists"
            ) from exc

        await queue_password_link(self._db, user_id=user.id, email=user.email)
        return user

    async def update_user(
        self,
        *,
        user_id: uuid.UUID,
        full_name: str | None = None,
        is_active: bool | None = None,
        is_admin: bool | None = None,
        actor_id: uuid.UUID | None = None,
    ) -> TenantUser:
        """Change a staff account. Deactivating it also signs the person out.

        Raises:
            StaffNotFound: unknown account, or one outside the caller's scope.
            LastAdminError: the change would leave no active admin.
            PermissionDenied: ``actor_id`` is changing their own Admin role.
        """
        user = await self.get_user(user_id)
        if user.is_admin and user.is_active and (is_admin is False or is_active is False):
            await self._require_another_admin(user.id)
        if is_admin is not None and user.is_admin != is_admin and user.id == actor_id:
            raise PermissionDenied("You can't change your own roles. Ask another admin.")
        changed = False
        if full_name is not None and user.full_name != full_name:
            user.full_name = full_name
            changed = True
        if is_active is not None and user.is_active != is_active:
            user.is_active = is_active
            changed = True
            if not is_active:
                await SessionService(
                    db=self._db, model_cls=TenantSession, redis=self._redis
                ).revoke_all_for_user(user.id)
        if is_admin is not None and user.is_admin != is_admin:
            user.is_admin = is_admin
            changed = True
        if changed:
            user.updated_at = datetime.now(UTC)
        return user

    async def _require_another_admin(self, user_id: uuid.UUID) -> None:
        """Lock every active admin row, so two admins removing each other at
        the same moment run one after the other and the second is refused."""
        admin_ids = (
            await self._db.scalars(
                select(TenantUser.id)
                .where(
                    TenantUser.is_admin.is_(True),
                    TenantUser.is_active.is_(True),
                    TenantUser.impersonation_id.is_(None),
                )
                .order_by(TenantUser.id)
                .with_for_update()
            )
        ).all()
        if not set(admin_ids) - {user_id}:
            raise LastAdminError(
                "This is the SACCO's only active admin. Make someone else an admin first."
            )

    async def email_password_link(self, *, user_id: uuid.UUID) -> TenantUser:
        """Email the person a link to choose a new password.

        Raises:
            StaffNotFound: unknown account, or one outside the caller's scope.
            StaffInactive: the account is off, so a link would not work.
        """
        user = await self.get_user(user_id)
        if not user.is_active:
            raise StaffInactive("This person is inactive. Make them active first.")
        await queue_password_link(self._db, user_id=user.id, email=user.email)
        return user

    async def tell_other_admins(self, user: TenantUser, *, change: str) -> None:
        """Announce a platform-made change to the SACCO's other active admins."""
        from app.core.notifications.service import NotificationService  # noqa: PLC0415

        notices = NotificationService(self._db)
        for admin in await self.list_users():
            if admin.is_admin and admin.is_active and admin.id != user.id:
                await notices.publish(
                    event_code="platform_admin_change",
                    recipient_kind="tenant_user",
                    recipient_user_id=admin.id,
                    recipient_email=admin.email,
                    context={"change": change, "admin_email": user.email},
                )
