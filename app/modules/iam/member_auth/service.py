"""MemberAuthService — member portal authentication (Phase 4a).

Mirrors TenantAuthService but queries Member (not TenantUser), creates
MemberSession rows, and issues JWTs with aud="member:<slug>". The signing key
is still looked up with audience "tenant" (the DB column value) — the aud claim
alone provides member/operator isolation.

Login/refresh/logout/me are added in the next task.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002

from app.core.config import get_settings
from app.core.observability import metrics
from app.modules.iam.auth_audit import write_member_auth_event
from app.modules.iam.lockout import is_locked, record_attempt
from app.modules.iam.lockout import reset as reset_lockout
from app.modules.iam.member_auth.schemas import MemberTokenResponse
from app.modules.iam.passwords.service import check_password, hash_password, needs_rehash
from app.modules.iam.refusals import CodeRefused, mask_email, save_refusal
from app.modules.iam.reset_links import (
    consume,
    publish_reset_notice,
    queue_password_link,
    remember_code,
    require_unused,
)
from app.modules.iam.reset_tokens import ResetTokenExpired, make_reset_token, verify_reset_token
from app.modules.iam.sessions.models import MemberSession
from app.modules.iam.sessions.service import SessionService
from app.modules.iam.tokens.service import (
    decode_token,
    encode_access_token,
    encode_refresh_token,
    get_unverified_kid,
)
from app.modules.members.models import Member

_log = structlog.get_logger(__name__)

# Signing-key DB column value — reused; the JWT aud claim is "member:<slug>".
_KEY_AUDIENCE = "tenant"
# Operator-issued set-password tokens live longer than self-service resets:
# the operator delivers them out of band (until Phase 3 email).
OPERATOR_SET_PASSWORD_TTL = 86400  # 24h


class MemberAuthService:
    """Orchestrates member portal authentication.

    Args:
        db:          AsyncSession scoped to the tenant schema (search_path set).
        key_service: KeyService instance backed by a platform schema session.
        redis:       Optional Redis async client for jti + reset-token tracking.
        tenant_slug: Slug of the current tenant; embedded in aud as "member:<slug>".
    """

    def __init__(
        self,
        db: AsyncSession,
        key_service: Any,
        redis: Any | None,
        tenant_slug: str,
    ) -> None:
        self._db = db
        self._key_service = key_service
        self._redis = redis
        self._slug = tenant_slug
        self._audience = f"member:{tenant_slug}"
        self._session_svc = SessionService(db=db, model_cls=MemberSession, redis=redis)

    async def _get_member_by_id(self, member_id: uuid.UUID) -> Member | None:
        result = await self._db.execute(select(Member).where(Member.id == member_id))
        return result.scalar_one_or_none()

    async def _get_member_by_email(self, email: str) -> Member | None:
        result = await self._db.execute(select(Member).where(Member.email == email))
        return result.scalar_one_or_none()

    @staticmethod
    def _is_eligible(member: Member) -> bool:
        """A member may log in only when enabled, password-set, and active."""
        return bool(
            member.portal_enabled
            and member.hashed_password
            and member.status == "active"
        )

    async def _decode(self, token: str, detail: str) -> dict[str, object]:
        """Extract kid, fetch verification key, decode + verify the JWT.

        Raises HTTPException 401 with *detail* on any failure.
        """
        try:
            kid = get_unverified_kid(token)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=detail) from exc
        try:
            public_key_pem, algorithm, _aud = await self._key_service.get_verification_key(kid)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=detail) from exc
        try:
            return decode_token(
                token,
                audience=self._audience,
                public_key_pem=public_key_pem,
                algorithm=algorithm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=detail) from exc

    # ── refusals ──────────────────────────────────────────────────────────

    async def _record_refusal(
        self,
        operation: str,
        user_id: uuid.UUID | None,
        label: str | None,
        ip_address: str | None,
        **details: Any,
    ) -> None:
        await save_refusal(
            self._db,
            write_member_auth_event,
            operation=operation,
            actor_id=user_id,
            actor_label=label,
            tenant_slug=self._slug,
            after_state={**details, "ip_address": ip_address},
        )

    # ── login ─────────────────────────────────────────────────────────────

    async def login(
        self,
        email: str,
        password: str,
        user_agent: str | None,
        ip_address: str | None,
    ) -> MemberTokenResponse:
        """Verify credentials → create session → issue tokens.

        Raises:
            HTTPException 401: unknown email, wrong password, or ineligible member.
            HTTPException 423: account locked due to too many failed attempts.
        """
        settings = get_settings()
        member = await self._get_member_by_email(email)

        # From here to the refusals, treat an unknown or closed account exactly like a
        # real one: same lockout, same password work, same answer. Only the audit
        # entry says which it was.
        who = member.id if member else None
        label = member.email if member else mask_email(email)

        locked, retry_after = await is_locked(email, self._redis)
        if locked:
            await self._record_refusal(
                "login_locked", who, label, ip_address, reason="locked", retry_after=retry_after
            )
            metrics.auth_login_attempts.add(
                1, {"outcome": "locked", "actor_type": "member"}
            )
            raise HTTPException(
                status_code=423,
                detail="Account locked due to too many failed attempts",
                headers={"Retry-After": str(retry_after)},
            )

        # Always checked, even when the answer is already no: see check_password.
        password_ok = check_password(password, member.hashed_password if member else None)
        if (
            member is None
            or not member.hashed_password
            or not self._is_eligible(member)
            or not password_ok
        ):
            if member is None:
                reason = "unknown_account"
            elif not self._is_eligible(member):
                reason = "account_not_active"
            else:
                reason = "bad_password"
            extra = (
                {"locked_for_minutes": settings.auth_lockout_duration_minutes}
                if await record_attempt(email, self._redis)
                else {}
            )
            await self._record_refusal(
                "login_failed", who, label, ip_address, reason=reason, **extra
            )
            metrics.auth_login_attempts.add(
                1, {"outcome": "invalid_credentials", "actor_type": "member"}
            )
            raise HTTPException(status_code=401, detail="Invalid credentials")

        await reset_lockout(email, self._redis)
        if needs_rehash(member.hashed_password):
            member.hashed_password = hash_password(password)

        kid, private_key_pem, algorithm = await self._key_service.get_active_signing_key(
            _KEY_AUDIENCE
        )
        jti = str(uuid.uuid4())
        session_row = await self._session_svc.create(
            user_id=member.id,
            jti=jti,
            user_agent=user_agent,
            ip_address=ip_address,
            refresh_ttl_seconds=settings.jwt_refresh_ttl_member_seconds,
        )
        await self._db.flush()

        access_ttl = settings.jwt_access_ttl_seconds
        access_token = encode_access_token(
            sub=str(member.id),
            audience=self._audience,
            session_id=str(session_row.id),
            actor_type="member",
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=access_ttl,
        )
        refresh_token = encode_refresh_token(
            sub=str(member.id),
            audience=self._audience,
            session_id=str(session_row.id),
            jti=jti,
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=settings.jwt_refresh_ttl_member_seconds,
        )

        # last_login_at via targeted UPDATE — bypasses the AuditableMixin diff so
        # routine logins don't spam the audit log (same spirit as last_used_at).
        await self._db.execute(
            update(Member)
            .where(Member.id == member.id)
            .values(last_login_at=datetime.now(UTC))
        )

        await write_member_auth_event(
            db=self._db,
            operation="login_success",
            actor_id=member.id,
            actor_label=member.email,
            tenant_slug=self._slug,
            after_state={"session_id": str(session_row.id), "ip_address": ip_address},
        )
        _log.info("member_auth.login_success", member_id=str(member.id), tenant=self._slug)
        metrics.auth_login_attempts.add(1, {"outcome": "success", "actor_type": "member"})
        return MemberTokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=access_ttl,
        )

    # ── refresh ───────────────────────────────────────────────────────────

    async def refresh(self, refresh_token: str) -> MemberTokenResponse:
        """Issue a new access token from a valid, non-revoked refresh token.

        Does NOT rotate the refresh token — the same session stays active.
        """
        settings = get_settings()
        claims = await self._decode(refresh_token, "Invalid or expired refresh token")

        session_id_str = claims.get("session_id")
        jti = claims.get("jti")
        if not session_id_str or not jti:
            raise HTTPException(status_code=401, detail="Malformed token claims")
        try:
            session_id = uuid.UUID(str(session_id_str))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Malformed session_id claim") from exc

        session_row = await self._session_svc.get_by_session_id(session_id)
        if session_row is None:
            raise HTTPException(status_code=401, detail="Session not found")
        if session_row.revoked_at is not None:
            raise HTTPException(status_code=401, detail="Session has been revoked")
        if session_row.expires_at < datetime.now(UTC):
            raise HTTPException(status_code=401, detail="Session has expired")
        if session_row.jti != str(jti):
            raise HTTPException(status_code=401, detail="Token jti mismatch")
        if not await self._session_svc.is_jti_valid(str(jti)):
            raise HTTPException(status_code=401, detail="Session has been revoked")

        kid, private_key_pem, algorithm = await self._key_service.get_active_signing_key(
            _KEY_AUDIENCE
        )
        access_ttl = settings.jwt_access_ttl_seconds
        access_token = encode_access_token(
            sub=str(claims["sub"]),
            audience=self._audience,
            session_id=str(session_id_str),
            actor_type="member",
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=access_ttl,
        )
        await self._session_svc.update_last_used(session_id)
        await write_member_auth_event(
            db=self._db,
            operation="refresh",
            actor_id=uuid.UUID(str(claims["sub"])),
            tenant_slug=self._slug,
            after_state={"session_id": str(session_id_str)},
        )
        return MemberTokenResponse(
            access_token=access_token, refresh_token=None, expires_in=access_ttl
        )

    # ── logout ────────────────────────────────────────────────────────────

    async def logout(self, access_token: str) -> None:
        """Revoke the session associated with the given access token."""
        claims = await self._decode(access_token, "Invalid or expired access token")
        session_id_str = claims.get("session_id")
        if not session_id_str:
            raise HTTPException(status_code=401, detail="Malformed token claims")
        try:
            session_id = uuid.UUID(str(session_id_str))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Malformed session_id claim") from exc

        await self._session_svc.revoke(session_id)
        await write_member_auth_event(
            db=self._db,
            operation="logout",
            actor_id=uuid.UUID(str(claims["sub"])),
            tenant_slug=self._slug,
            after_state={"session_id": str(session_id_str)},
        )

    # ── me ────────────────────────────────────────────────────────────────

    async def me(self, access_token: str) -> Member:
        """Return the authenticated Member for the given access token."""
        claims = await self._decode(access_token, "Invalid or expired access token")
        session_id_str = claims.get("session_id")
        sub = claims.get("sub")
        if not session_id_str or not sub:
            raise HTTPException(status_code=401, detail="Malformed token claims")
        try:
            session_id = uuid.UUID(str(session_id_str))
            member_id = uuid.UUID(str(sub))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Malformed token claims") from exc

        session_row = await self._session_svc.get_by_session_id(session_id)
        if session_row is None or session_row.revoked_at is not None:
            raise HTTPException(status_code=401, detail="Session not found or revoked")

        member = await self._get_member_by_id(member_id)
        if member is None:
            raise HTTPException(status_code=401, detail="Member not found")
        return member

    # ── enable_access (operator) ────────────────────────────────────────────

    async def enable_access(self, member_id: uuid.UUID) -> tuple[str, int]:
        """Enable portal access for a member and mint a one-time set-password token.

        Staff see the returned code; the member is also emailed their own link.
        Using either one ends the other.

        Raises:
            HTTPException 404: member not found.
            HTTPException 400: member has no email.
        """
        settings = get_settings()
        member = await self._get_member_by_id(member_id)
        if member is None:
            raise HTTPException(status_code=404, detail="Member not found")
        if not member.email:
            raise HTTPException(
                status_code=400,
                detail="Member has no email; cannot enable portal access",
            )

        member.portal_enabled = True

        token, jti = make_reset_token(
            str(member.id), settings.app_secret_key, ttl=OPERATOR_SET_PASSWORD_TTL
        )
        if self._redis is not None:
            await remember_code(
                self._redis,
                kind="member",
                user_id=member.id,
                jti=jti,
                ttl=OPERATOR_SET_PASSWORD_TTL,
            )
        await queue_password_link(
            self._db, user_id=member.id, email=member.email, kind="member"
        )

        await write_member_auth_event(
            db=self._db,
            operation="portal_access_enabled",
            actor_id=member.id,
            actor_label=member.email,
            tenant_slug=self._slug,
            table_name="members",
        )
        _log.info("member_auth.enable_access", member_id=str(member.id), tenant=self._slug)
        return token, OPERATOR_SET_PASSWORD_TTL

    # ── reset_request (self-service) ────────────────────────────────────────

    async def reset_request(self, email: str) -> None:
        """Request a member password reset. Always returns None (anti-enumeration)."""
        member = await self._get_member_by_email(email)
        if member is None or not member.portal_enabled:
            return

        await write_member_auth_event(
            db=self._db,
            operation="password_reset_requested",
            actor_id=member.id,
            actor_label=member.email,
            tenant_slug=self._slug,
            table_name="members",
        )

        await publish_reset_notice(
            self._db, kind="member", user_id=member.id, email=member.email
        )

    # ── reset_confirm ───────────────────────────────────────────────────────

    async def reset_confirm(
        self, token: str, new_password: str, ip_address: str | None = None
    ) -> None:
        """Set a new password with a code or emailed link. A refused code is recorded."""
        try:
            await self._reset_confirm(token, new_password)
        except CodeRefused as exc:
            reason, user_id = exc.reason, exc.user_id

            async def write(db: AsyncSession, operation: str) -> None:
                # A code can name an account this log knows nothing of (another SACCO's).
                email = None
                if user_id is not None:
                    email = await db.scalar(select(Member.email).where(Member.id == user_id))
                await write_member_auth_event(
                    db=db,
                    operation=operation,
                    actor_id=user_id if email is not None else None,
                    actor_label=email,
                    tenant_slug=self._slug,
                    after_state={"reason": reason, "ip_address": ip_address},
                )

            await save_refusal(self._db, write, operation="password_reset_failed")
            raise

    async def _reset_confirm(self, token: str, new_password: str) -> None:
        """Confirm a member password reset.

        Raises:
            HTTPException 400: invalid/expired token, already-consumed JTI,
                               member not found, or new password too short.
        """
        settings = get_settings()
        try:
            payload = verify_reset_token(token, settings.app_secret_key)
        except ValueError as exc:
            expired = isinstance(exc, ResetTokenExpired)
            raise CodeRefused(
                f"Invalid reset token: {exc}",
                reason="expired_code" if expired else "invalid_code",
                user_id=exc.sub if isinstance(exc, ResetTokenExpired) else None,
            ) from exc

        member_id_str = str(payload["sub"])

        await require_unused(self._redis, kind="member", token=token, payload=payload)

        try:
            member_id = uuid.UUID(member_id_str)
        except ValueError as exc:
            raise CodeRefused("Malformed token payload", reason="invalid_code") from exc

        member = await self._get_member_by_id(member_id)
        if member is None:
            raise CodeRefused("Invalid reset token", reason="unknown_account")

        try:
            member.hashed_password = hash_password(new_password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        await consume(self._redis, kind="member", token=token, payload=payload)

        await self._session_svc.revoke_all_for_user(member_id)
        await write_member_auth_event(
            db=self._db,
            operation="password_reset_confirmed",
            actor_id=member_id,
            actor_label=member.email,
            tenant_slug=self._slug,
            table_name="members",
        )
        _log.info(
            "member_auth.password_reset_confirmed",
            member_id=str(member.id),
            tenant=self._slug,
        )
