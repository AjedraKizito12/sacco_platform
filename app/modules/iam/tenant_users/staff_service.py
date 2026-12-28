"""StaffService: a SACCO's own staff accounts (tenant_users).

Runs in a tenant-schema session. Two callers:
  * the SACCO admin, through /staff (every staff account);
  * platform admins, through /platform/tenants/{id}/users with
    ``admins_only=True`` (they may set up or restore the SACCO's admin and
    nothing else).

Impersonation shadow rows are never returned or changed. Audit rows come from
AuditableMixin on TenantUser. Set-password codes last 24h (vs 15min for
self-service) so whoever issued one has time to hand it over.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.modules.iam.reset_tokens import make_reset_token
from app.modules.iam.sessions.models import TenantSession
from app.modules.iam.sessions.service import SessionService
from app.modules.iam.tenant_users.models import TenantUser

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

# 24h reset TTL for admin-initiated resets (vs 15min for self-service).
_ADMIN_RESET_TTL_SECONDS = 24 * 60 * 60


class StaffConflict(Exception):
    """Raised when a tenant_user with the requested email already exists."""


class StaffNotFound(Exception):
    """Raised when the account does not exist or is out of the caller's scope."""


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
    ) -> tuple[TenantUser, str]:
        """Create a new tenant_user and return (user, password_reset_token).

        The token is a single-use HMAC with a 24h TTL stored in Redis. The
        caller delivers it out of band until Phase 3 ships email.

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

        return user, await self._issue_set_password_code(user)

    async def update_user(
        self,
        *,
        user_id: uuid.UUID,
        full_name: str | None = None,
        is_active: bool | None = None,
        is_admin: bool | None = None,
    ) -> TenantUser:
        """Change a staff account. Deactivating it also signs the person out.

        Raises:
            StaffNotFound: unknown account, or one outside the caller's scope.
            LastAdminError: the change would leave no active admin.
        """
        user = await self.get_user(user_id)
        if user.is_admin and user.is_active and (is_admin is False or is_active is False):
            await self._require_another_admin(user.id)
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

    async def initiate_password_reset(self, *, user_id: uuid.UUID) -> tuple[TenantUser, str]:
        """Issue a one-time set-password code for a staff account."""
        user = await self.get_user(user_id)
        return user, await self._issue_set_password_code(user)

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

    async def _issue_set_password_code(self, user: TenantUser) -> str:
        token, jti = make_reset_token(
            user_id=str(user.id),
            secret=get_settings().app_secret_key,
            ttl=_ADMIN_RESET_TTL_SECONDS,
        )
        if self._redis is not None:
            await self._redis.set(f"iam:pwreset:{jti}", "1", ex=_ADMIN_RESET_TTL_SECONDS)

        from app.core.notifications.service import NotificationService  # noqa: PLC0415

        await NotificationService(self._db).publish(
            event_code="password_reset",
            recipient_kind="tenant_user",
            recipient_user_id=user.id,
            recipient_email=user.email,
            context={},
        )
        return token

    @staticmethod
    def admin_reset_ttl_seconds() -> int:
        """Exposed so the API layer can include it in the response shape."""
        return _ADMIN_RESET_TTL_SECONDS
