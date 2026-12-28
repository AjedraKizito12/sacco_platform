"""The platform's side of support access to a SACCO.

A platform user asks (``request``); only the SACCO's admin can grant it
(sacco_service.py), which creates the support_impersonations row. This service
then mints the view-only sign-in, and ends or revokes it.

``request``, the queries and ``mint_tenant_token`` need a platform-scoped
session (get_platform_session). ``revoke`` also runs from a tenant session.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy import text as sql_text
from sqlalchemy.exc import IntegrityError

from app.core import db as _core_db  # accessed at call time for testability
from app.core.config import get_settings
from app.core.notifications.service import NotificationService
from app.modules.iam.keys.service import KeyService
from app.modules.iam.sessions.models import TenantSession
from app.modules.iam.sessions.service import SessionService
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.iam.tokens.service import (
    encode_access_token,
    encode_refresh_token,
)
from app.platform_.impersonations.exceptions import (
    ImpersonationGone,
    SupportRequestClosed,
    SupportRequestNotFound,
)
from app.platform_.impersonations.models import SupportAccessRequest, SupportImpersonation
from app.platform_.impersonations.schemas import MintTenantTokenOut
from app.platform_.models import PlatformUser, Tenant

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

# An unanswered request lapses, so an old one can't be approved by surprise.
_REQUEST_LIFETIME = timedelta(hours=24)


class ImpersonationService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def request(
        self,
        *,
        platform_user_id: uuid.UUID,
        tenant_id: uuid.UUID,
        reason: str,
    ) -> SupportAccessRequest:
        """Ask the SACCO's admin for view-only access. Grants nothing itself.

        Raises:
            ValueError: reason too short, tenant unknown/inactive, or a
                request from this user is already waiting.
        """
        if len(reason.strip()) < 10:
            raise ValueError("reason must be at least 10 characters")

        tenant = await self._session.get(Tenant, tenant_id)
        if tenant is None or not tenant.is_active:
            raise ValueError(f"Tenant {tenant_id} not found or inactive")

        now = datetime.now(UTC)
        await self._session.execute(
            update(SupportAccessRequest)
            .where(
                SupportAccessRequest.tenant_id == tenant_id,
                SupportAccessRequest.platform_user_id == platform_user_id,
                SupportAccessRequest.status == "pending",
                SupportAccessRequest.expires_at <= now,
            )
            .values(status="expired")
        )
        request = SupportAccessRequest(
            tenant_id=tenant_id,
            platform_user_id=platform_user_id,
            reason=reason.strip(),
            status="pending",
            requested_at=now,
            expires_at=now + _REQUEST_LIFETIME,
        )
        self._session.add(request)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ValueError(
                "A request is already waiting for this SACCO's admin"
            ) from exc
        await self._notify_sacco_admins(tenant, platform_user_id, request.reason)
        return request

    async def _notify_sacco_admins(
        self, tenant: Tenant, platform_user_id: uuid.UUID, reason: str
    ) -> None:
        requester = await self._session.get(PlatformUser, platform_user_id)
        async with _core_db.AsyncSessionFactory() as tenant_db, tenant_db.begin():
            await tenant_db.execute(
                sql_text(f"SET LOCAL search_path TO {tenant.schema_name}, platform")
            )
            admins = await tenant_db.scalars(
                select(TenantUser).where(
                    TenantUser.is_admin.is_(True),
                    TenantUser.is_active.is_(True),
                    TenantUser.impersonation_id.is_(None),
                )
            )
            notices = NotificationService(tenant_db)
            for admin in admins.all():
                await notices.publish(
                    event_code="support_access_requested",
                    recipient_kind="tenant_user",
                    recipient_user_id=admin.id,
                    recipient_email=admin.email,
                    context={
                        "requested_by": requester.full_name if requester else "A platform user",
                        "reason": reason,
                        "minutes": str(get_settings().impersonation_max_minutes),
                    },
                )

    async def my_requests(
        self, *, platform_user_id: uuid.UUID, tenant_id: uuid.UUID | None = None
    ) -> list[SupportAccessRequest]:
        """A platform user's own requests, newest first."""
        q = select(SupportAccessRequest).where(
            SupportAccessRequest.platform_user_id == platform_user_id
        )
        if tenant_id is not None:
            q = q.where(SupportAccessRequest.tenant_id == tenant_id)
        rows = await self._session.scalars(
            q.order_by(SupportAccessRequest.requested_at.desc()).limit(50)
        )
        return list(rows.all())

    async def cancel_request(
        self, *, request_id: uuid.UUID, platform_user_id: uuid.UUID
    ) -> SupportAccessRequest:
        """Withdraw one's own waiting request."""
        request = await self._session.scalar(
            select(SupportAccessRequest)
            .where(
                SupportAccessRequest.id == request_id,
                SupportAccessRequest.platform_user_id == platform_user_id,
            )
            .with_for_update()
        )
        if request is None:
            raise SupportRequestNotFound("Support access request not found")
        if request.status != "pending":
            raise SupportRequestClosed("This request is no longer waiting for a decision")
        request.status = "cancelled"
        request.decided_at = datetime.now(UTC)
        return request

    async def get_by_id(
        self, impersonation_id: uuid.UUID
    ) -> SupportImpersonation | None:
        return await self._session.get(SupportImpersonation, impersonation_id)

    async def get_active_for_user(
        self, *, platform_user_id: uuid.UUID
    ) -> list[SupportImpersonation]:
        """Return non-ended, non-revoked, non-expired impersonations for a user."""
        now = datetime.now(UTC)
        q = (
            select(SupportImpersonation)
            .where(
                SupportImpersonation.platform_user_id == platform_user_id,
                SupportImpersonation.ended_at.is_(None),
                SupportImpersonation.revoked_at.is_(None),
                SupportImpersonation.expires_at > now,
            )
            .order_by(SupportImpersonation.started_at.desc())
        )
        result = await self._session.execute(q)
        return list(result.scalars().all())

    async def get_all_active(self) -> list[SupportImpersonation]:
        """Return ALL non-ended, non-revoked, non-expired impersonations."""
        now = datetime.now(UTC)
        q = (
            select(SupportImpersonation)
            .where(
                SupportImpersonation.ended_at.is_(None),
                SupportImpersonation.revoked_at.is_(None),
                SupportImpersonation.expires_at > now,
            )
            .order_by(SupportImpersonation.started_at.desc())
        )
        result = await self._session.execute(q)
        return list(result.scalars().all())

    async def is_active(self, impersonation_id: uuid.UUID) -> bool:
        """True iff the row exists, is not ended, not revoked, not expired."""
        row = await self.get_by_id(impersonation_id)
        if row is None:
            return False
        if row.ended_at is not None or row.revoked_at is not None:
            return False
        return row.expires_at > datetime.now(UTC)

    async def end(
        self,
        *,
        impersonation_id: uuid.UUID,
        ended_by: uuid.UUID,
    ) -> SupportImpersonation:
        """Mark an impersonation as ended by its owner.

        Deactivates the shadow tenant_user (if minted) and revokes all its
        tenant sessions in the same cross-schema transaction.

        Idempotent: re-calling end() on an already-ended row is a no-op.
        """
        row = await self._session.get(SupportImpersonation, impersonation_id)
        if row is None:
            raise ValueError(f"Impersonation {impersonation_id} not found")
        if row.ended_at is not None or row.revoked_at is not None:
            return row
        row.ended_at = datetime.now(UTC)
        row.ended_by = ended_by
        await self._deactivate_shadow_and_revoke_sessions(row)
        return row

    async def revoke(
        self,
        *,
        impersonation_id: uuid.UUID,
        revoked_by: uuid.UUID | None,
    ) -> SupportImpersonation:
        """Forcibly revoke an impersonation (admin action).

        Callers verify the authority: a platform admin (revoked_by set), or
        the SACCO's own admin through sacco_service.py (revoked_by None).

        Deactivates the shadow tenant_user (if minted) and revokes all its
        tenant sessions in the same cross-schema transaction.

        Idempotent: re-calling revoke() on an already-revoked row is a no-op.
        """
        row = await self._session.get(SupportImpersonation, impersonation_id)
        if row is None:
            raise ValueError(f"Impersonation {impersonation_id} not found")
        if row.revoked_at is not None or row.ended_at is not None:
            return row
        row.revoked_at = datetime.now(UTC)
        row.revoked_by = revoked_by
        await self._deactivate_shadow_and_revoke_sessions(row)
        return row

    async def mint_tenant_token(
        self,
        *,
        impersonation_id: uuid.UUID,
        user_agent: str | None,
        ip_address: str | None,
        redis: Any | None = None,
    ) -> MintTenantTokenOut:
        """Mint a tenant access+refresh token pair for an active impersonation.

        Side effects:
        - Lazily creates the shadow tenant_user on first call (idempotent).
        - Creates a tenant_sessions row + Redis JTI key.
        - Updates support_impersonations.tenant_user_id on first call.

        Raises:
            ValueError: impersonation not found
            ImpersonationGone: ended, revoked, or expired
        """
        imp = await self._session.get(SupportImpersonation, impersonation_id)
        if imp is None:
            raise ValueError(f"Impersonation {impersonation_id} not found")
        if imp.ended_at is not None or imp.revoked_at is not None:
            raise ImpersonationGone("Impersonation has ended or been revoked")
        if imp.expires_at <= datetime.now(UTC):
            raise ImpersonationGone("Impersonation has expired")

        tenant = await self._session.get(Tenant, imp.tenant_id)
        if tenant is None or not tenant.is_active:
            raise ValueError(f"Tenant {imp.tenant_id} unavailable")

        platform_user = await self._session.get(PlatformUser, imp.platform_user_id)
        if platform_user is None:
            raise ValueError(f"Platform user {imp.platform_user_id} not found")

        # Fetch signing material BEFORE opening the secondary session — the
        # KeyService reads from the platform schema and we already hold that.
        kid, private_key_pem, algorithm = await KeyService(
            self._session
        ).get_active_signing_key("tenant")

        settings = get_settings()
        audience = f"tenant:{tenant.slug}"
        # Neither token may outlive the access the SACCO granted.
        seconds_left = max(1, int((imp.expires_at - datetime.now(UTC)).total_seconds()))
        access_ttl = min(settings.jwt_access_ttl_seconds, seconds_left)
        refresh_ttl = min(settings.jwt_refresh_ttl_tenant_seconds, seconds_left)

        # Cross-schema work: a new session bound to the tenant's schema.
        # Validation of schema_name was performed when the tenant was created.
        shadow_id: uuid.UUID
        access_token: str
        refresh_token: str
        async with _core_db.AsyncSessionFactory() as tenant_db:
            await tenant_db.execute(
                sql_text(
                    f"SET LOCAL search_path TO {tenant.schema_name}, platform"
                )
            )

            # Look up or create shadow tenant_user.
            shadow = await tenant_db.scalar(
                select(TenantUser).where(
                    TenantUser.impersonation_id == impersonation_id
                )
            )
            if shadow is None:
                shadow = TenantUser(
                    email=f"imp.{impersonation_id.hex[:12]}@platform.local",
                    full_name=(
                        f"{platform_user.full_name} "
                        f"(Platform Admin Impersonation)"
                    ),
                    is_active=True,
                    is_admin=True,
                    hashed_password=None,
                    impersonation_id=impersonation_id,
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
                tenant_db.add(shadow)
                await tenant_db.flush()
            elif not shadow.is_active:
                shadow.is_active = True
            shadow_id = shadow.id

            # Create the tenant session row.
            jti = str(uuid.uuid4())
            sess_row = await SessionService(
                db=tenant_db, model_cls=TenantSession, redis=redis
            ).create(
                user_id=shadow.id,
                jti=jti,
                user_agent=user_agent,
                ip_address=ip_address,
                refresh_ttl_seconds=refresh_ttl,
            )
            await tenant_db.flush()

            access_token = encode_access_token(
                sub=str(shadow.id),
                audience=audience,
                session_id=str(sess_row.id),
                actor_type="tenant_user",
                kid=kid,
                private_key_pem=private_key_pem,
                algorithm=algorithm,
                ttl_seconds=access_ttl,
            )
            refresh_token = encode_refresh_token(
                sub=str(shadow.id),
                audience=audience,
                session_id=str(sess_row.id),
                jti=jti,
                kid=kid,
                private_key_pem=private_key_pem,
                algorithm=algorithm,
                ttl_seconds=refresh_ttl,
            )
            await tenant_db.commit()

        # Back in the platform session: link the shadow into the impersonation row.
        if imp.tenant_user_id is None:
            imp.tenant_user_id = shadow_id

        return MintTenantTokenOut(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=access_ttl,
            tenant_slug=tenant.slug,
            impersonation_id=impersonation_id,
            impersonation_expires_at=imp.expires_at,
        )

    async def _deactivate_shadow_and_revoke_sessions(
        self, row: SupportImpersonation
    ) -> None:
        """Flip the shadow tenant_user inactive and revoke its tenant sessions.

        Runs in a secondary tenant-scoped session for cross-schema work.
        No-op if no shadow user has been minted yet (tenant_user_id IS NULL).
        """
        if row.tenant_user_id is None:
            return

        tenant = await self._session.get(Tenant, row.tenant_id)
        if tenant is None:
            return  # tenant gone; nothing to clean up

        async with _core_db.AsyncSessionFactory() as tenant_db:
            await tenant_db.execute(
                sql_text(
                    f"SET LOCAL search_path TO {tenant.schema_name}, platform"
                )
            )
            shadow = await tenant_db.get(TenantUser, row.tenant_user_id)
            if shadow is not None and shadow.is_active:
                shadow.is_active = False
                shadow.updated_at = datetime.now(UTC)
            # Revoke every session belonging to the shadow user.
            await SessionService(
                db=tenant_db, model_cls=TenantSession, redis=None
            ).revoke_all_for_user(row.tenant_user_id)
            await tenant_db.commit()

    @staticmethod
    def compute_expires_at(*, started_at: datetime | None = None) -> datetime:
        """Compute expires_at from settings.impersonation_max_minutes.

        Pure helper exposed so the executor and any future re-mint code
        can stay in sync.
        """
        settings = get_settings()
        anchor = started_at or datetime.now(UTC)
        return anchor + timedelta(minutes=settings.impersonation_max_minutes)
