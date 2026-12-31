"""TenantAuthService — login, refresh, and logout for tenant users.

Mirrors PlatformAuthService (Plan 05) with three differences:
  1. Queries TenantUser instead of PlatformUser.
  2. Creates TenantSession rows (no schema= — resolved via search_path).
  3. JWT audience claim is "tenant:<slug>" rather than "platform".
     KeyService is still called with audience="tenant" (the DB column value).

Plans that modify this file later:
  Plan 10: lockout.record_attempt() / lockout.is_locked() calls in login()
  Plan 11: structlog audit event calls in login(), refresh(), logout()
  Plan 07: add me() method
  Plan 08: add reset_request() and reset_confirm() methods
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
from app.modules.iam.auth_audit import write_tenant_auth_event
from app.modules.iam.lockout import is_locked, record_attempt
from app.modules.iam.lockout import reset as reset_lockout
from app.modules.iam.passwords.service import check_password, hash_password, needs_rehash
from app.modules.iam.refusals import CodeRefused, mask_email, save_refusal
from app.modules.iam.reset_links import consume, publish_reset_notice, require_unused
from app.modules.iam.reset_tokens import ResetTokenExpired, verify_reset_token
from app.modules.iam.roles import access
from app.modules.iam.roles.models import StaffRole
from app.modules.iam.roles.service import RoleService
from app.modules.iam.sessions.models import TenantSession
from app.modules.iam.sessions.service import SessionService
from app.modules.iam.tenant_auth.schemas import TenantTokenResponse
from app.modules.iam.tenant_users.models import TenantUser
from app.modules.iam.tokens.service import (
    decode_token,
    encode_access_token,
    encode_refresh_token,
    get_unverified_kid,
)

_log = structlog.get_logger(__name__)

# Signing key DB column value — used to look up the key, not the JWT aud claim.
_KEY_AUDIENCE = "tenant"


class TenantAuthService:
    """Orchestrates tenant user authentication.

    Args:
        db:          AsyncSession scoped to the tenant schema (search_path set).
        key_service: KeyService instance backed by a platform schema session.
        redis:       Optional Redis async client for O(1) jti revocation checks.
        tenant_slug: Slug of the current tenant (from X-Tenant-Slug header).
                     Embedded in the JWT ``aud`` claim as ``"tenant:<slug>"``.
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
        self._audience = f"tenant:{tenant_slug}"
        self._session_svc = SessionService(
            db=db,
            model_cls=TenantSession,
            redis=redis,
        )

    async def _decode(self, token: str, detail: str) -> dict[str, object]:
        """Extract kid, fetch verification key, then decode and verify the JWT.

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
            write_tenant_auth_event,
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
    ) -> TenantTokenResponse:
        """Full login flow: verify credentials → create session → issue tokens.

        Raises:
            HTTPException 401: unknown email, wrong password, or inactive user.
            HTTPException 423: account locked due to too many failed attempts.
        """
        settings = get_settings()

        # Look up user — generic 401 for both unknown and inactive to
        # prevent user enumeration.
        result = await self._db.execute(
            select(TenantUser).where(TenantUser.email == email)
        )
        user = result.scalar_one_or_none()

        # From here to the refusals, treat an unknown or closed account exactly like a
        # real one: same lockout, same password work, same answer. Only the audit
        # entry says which it was.
        who = user.id if user else None
        label = user.email if user else mask_email(email)

        locked, retry_after = await is_locked(email, self._redis)
        if locked:
            await self._record_refusal(
                "login_locked", who, label, ip_address, reason="locked", retry_after=retry_after
            )
            metrics.auth_login_attempts.add(
                1, {"outcome": "locked", "actor_type": "tenant_user"}
            )
            raise HTTPException(
                status_code=423,
                detail="Account locked due to too many failed attempts",
                headers={"Retry-After": str(retry_after)},
            )

        # Always checked, even when the answer is already no: see check_password.
        password_ok = check_password(password, user.hashed_password if user else None)
        if user is None or not user.hashed_password or not user.is_active or not password_ok:
            if user is None:
                reason = "unknown_account"
            elif not user.is_active:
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
                1, {"outcome": "invalid_credentials", "actor_type": "tenant_user"}
            )
            raise HTTPException(status_code=401, detail="Invalid credentials")

        # Successful auth — clear lockout state.
        await reset_lockout(email, self._redis)

        # Transparent rehash — upgrade argon2id parameters if needed.
        if needs_rehash(user.hashed_password):
            user.hashed_password = hash_password(password)

        # Fetch active signing key for the tenant audience (DB column = "tenant").
        kid, private_key_pem, algorithm = await self._key_service.get_active_signing_key(
            _KEY_AUDIENCE
        )

        # Pre-generate JTI — same value stored on session row and in the
        # refresh token claims.
        jti = str(uuid.uuid4())

        # Create session row (also writes jti to Redis if redis is set).
        session_row = await self._session_svc.create(
            user_id=user.id,
            jti=jti,
            user_agent=user_agent,
            ip_address=ip_address,
            refresh_ttl_seconds=settings.jwt_refresh_ttl_tenant_seconds,
        )
        # Flush so the ORM applies the Python-side default for session_row.id
        # before we embed it in the JWT payload.
        await self._db.flush()

        # Issue tokens. JWT aud = "tenant:<slug>".
        access_ttl = settings.jwt_access_ttl_seconds
        access_token = encode_access_token(
            sub=str(user.id),
            audience=self._audience,
            session_id=str(session_row.id),
            actor_type="tenant_user",
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=access_ttl,
        )
        refresh_token = encode_refresh_token(
            sub=str(user.id),
            audience=self._audience,
            session_id=str(session_row.id),
            jti=jti,
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=settings.jwt_refresh_ttl_tenant_seconds,
        )

        # A targeted UPDATE, so a routine sign-in adds no audit row (as for members).
        await self._db.execute(
            update(TenantUser)
            .where(TenantUser.id == user.id)
            .values(last_login_at=datetime.now(UTC))
        )

        await write_tenant_auth_event(
            db=self._db,
            operation="login_success",
            actor_id=user.id,
            actor_label=user.email,
            tenant_slug=self._slug,
            after_state={
                "session_id": str(session_row.id),
                "user_agent": user_agent,
                "ip_address": ip_address,
            },
        )

        _log.info("tenant_auth.login_success", user_id=str(user.id), tenant=self._slug)
        metrics.auth_login_attempts.add(
            1, {"outcome": "success", "actor_type": "tenant_user"}
        )
        return TenantTokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=access_ttl,
        )

    # ── refresh ───────────────────────────────────────────────────────────

    async def refresh(self, refresh_token: str) -> TenantTokenResponse:
        """Issue a new access token from a valid, non-revoked refresh token.

        Does NOT rotate the refresh token — the same session stays active.

        Raises:
            HTTPException 401: malformed token, invalid signature, expired token,
                               or revoked/expired session.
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

        # Fetch session — must exist, not be revoked, not be expired.
        session_row = await self._session_svc.get_by_session_id(session_id)
        if session_row is None:
            raise HTTPException(status_code=401, detail="Session not found")
        if session_row.revoked_at is not None:
            raise HTTPException(status_code=401, detail="Session has been revoked")
        if session_row.expires_at < datetime.now(UTC):
            raise HTTPException(status_code=401, detail="Session has expired")

        # Defense in depth: jti must match stored value.
        if session_row.jti != str(jti):
            raise HTTPException(status_code=401, detail="Token jti mismatch")

        # Check jti is still valid in Redis (fast revocation path).
        if not await self._session_svc.is_jti_valid(str(jti)):
            raise HTTPException(status_code=401, detail="Session has been revoked")

        # Issue new access token with fresh signing key.
        kid, private_key_pem, algorithm = await self._key_service.get_active_signing_key(
            _KEY_AUDIENCE
        )
        access_ttl = settings.jwt_access_ttl_seconds
        access_token = encode_access_token(
            sub=str(claims["sub"]),
            audience=self._audience,
            session_id=str(session_id_str),
            actor_type="tenant_user",
            kid=kid,
            private_key_pem=private_key_pem,
            algorithm=algorithm,
            ttl_seconds=access_ttl,
        )

        await self._session_svc.update_last_used(session_id)

        await write_tenant_auth_event(
            db=self._db,
            operation="refresh",
            actor_id=uuid.UUID(str(claims["sub"])),
            tenant_slug=self._slug,
            after_state={"session_id": str(session_id_str)},
        )

        _log.info("tenant_auth.refresh", session_id=str(session_id_str), tenant=self._slug)
        return TenantTokenResponse(
            access_token=access_token,
            refresh_token=None,
            expires_in=access_ttl,
        )

    # ── logout ────────────────────────────────────────────────────────────

    async def logout(self, access_token: str) -> None:
        """Revoke the session associated with the given access token.

        Raises:
            HTTPException 401: malformed or invalid access token.
        """
        claims = await self._decode(access_token, "Invalid or expired access token")

        session_id_str = claims.get("session_id")
        if not session_id_str:
            raise HTTPException(status_code=401, detail="Malformed token claims")

        try:
            session_id = uuid.UUID(str(session_id_str))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Malformed session_id claim") from exc

        await self._session_svc.revoke(session_id)

        await write_tenant_auth_event(
            db=self._db,
            operation="logout",
            actor_id=uuid.UUID(str(claims["sub"])),
            tenant_slug=self._slug,
            after_state={"session_id": str(session_id_str)},
        )

        _log.info("tenant_auth.logout", session_id=str(session_id_str), tenant=self._slug)

    # ── me ────────────────────────────────────────────────────────────────

    async def roles_and_permissions(
        self, user: TenantUser
    ) -> tuple[list[StaffRole], frozenset[str]]:
        roles = (await RoleService(self._db).roles_by_user([user.id])).get(user.id, [])
        return roles, await access.permissions_of(self._db, user)

    async def me(self, access_token: str) -> TenantUser:
        """Return the authenticated TenantUser for the given access token.

        Decodes the token using the tenant-specific audience ("tenant:<slug>"),
        verifies the session is not revoked, and returns the user row.
        The caller (API layer) converts it to TenantUserOut.

        Raises:
            HTTPException 401: invalid/expired token, revoked session, or
                               user not found.
        """
        claims = await self._decode(access_token, "Invalid or expired access token")

        session_id_str = claims.get("session_id")
        sub = claims.get("sub")
        if not session_id_str or not sub:
            raise HTTPException(status_code=401, detail="Malformed token claims")

        try:
            session_id = uuid.UUID(str(session_id_str))
            user_id = uuid.UUID(str(sub))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Malformed token claims") from exc

        session_row = await self._session_svc.get_by_session_id(session_id)
        if session_row is None or session_row.revoked_at is not None:
            raise HTTPException(status_code=401, detail="Session not found or revoked")

        result = await self._db.execute(
            select(TenantUser).where(TenantUser.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=401, detail="User not found")

        await write_tenant_auth_event(
            db=self._db,
            operation="me",
            actor_id=user.id,
            actor_label=user.email,
            tenant_slug=self._slug,
            after_state={"session_id": str(session_id_str)},
        )

        return user

    # ── reset_request ─────────────────────────────────────────────────────

    async def reset_request(self, email: str) -> None:
        """Request a password reset for a tenant user.

        Always returns None to prevent user enumeration. Identical flow to
        PlatformAuthService.reset_request() but queries TenantUser.
        Writes an audit event to the tenant audit_log.
        """
        result = await self._db.execute(
            select(TenantUser).where(TenantUser.email == email)
        )
        user = result.scalar_one_or_none()
        if user is None or user.impersonation_id is not None:
            return

        await write_tenant_auth_event(
            db=self._db,
            operation="password_reset_requested",
            actor_id=user.id,
            actor_label=user.email,
            tenant_slug=self._slug,
            table_name="tenant_users",
        )

        await publish_reset_notice(
            self._db, kind="tenant_user", user_id=user.id, email=user.email
        )

    # ── reset_confirm ─────────────────────────────────────────────────────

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
                    email = await db.scalar(select(TenantUser.email).where(TenantUser.id == user_id))
                await write_tenant_auth_event(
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
        """Confirm a tenant user password reset.

        Raises:
            HTTPException 400: invalid/expired token, already-consumed JTI,
                               user not found, or new password too short.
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

        user_id_str = str(payload["sub"])

        await require_unused(self._redis, kind="tenant_user", token=token, payload=payload)

        try:
            user_id = uuid.UUID(user_id_str)
        except ValueError as exc:
            raise CodeRefused("Malformed token payload", reason="invalid_code") from exc

        result = await self._db.execute(
            select(TenantUser).where(TenantUser.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user is None or user.impersonation_id is not None:
            raise CodeRefused("Invalid reset token", reason="unknown_account")

        try:
            user.hashed_password = hash_password(new_password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        await consume(self._redis, kind="tenant_user", token=token, payload=payload)

        await self._session_svc.revoke_all_for_user(user_id)

        await write_tenant_auth_event(
            db=self._db,
            operation="password_reset_confirmed",
            actor_id=user_id,
            actor_label=user.email,
            tenant_slug=self._slug,
            table_name="tenant_users",
        )

        _log.info(
            "tenant_auth.password_reset_confirmed",
            user_id=str(user.id),
            tenant=self._slug,
        )
