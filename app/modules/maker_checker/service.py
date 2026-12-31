from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.audit.service import PlatformAuditService, TenantAuditService
from app.core.observability import metrics
from app.core.outbox.publisher import EventPublisher
from app.modules.maker_checker.models.platform import (
    PlatformApprovalAction,
    PlatformApprovalRequest,
)
from app.modules.maker_checker.models.tenant import (
    ApprovalSettings,
    TenantApprovalAction,
    TenantApprovalRequest,
)
from app.modules.maker_checker.registry import (
    ApprovalTerms,
    ExecutionBlocked,
    approval_registry,
    approval_terms_registry,
    operation_type_permissions,
)
from app.workers.celery_app import celery_app

if TYPE_CHECKING:
    import uuid
    from decimal import Decimal

    from app.modules.maker_checker.models.mixins import ApprovalRequestMixin

_log = structlog.get_logger(__name__)

VALID_STATUSES_FOR_ACTION = {"pending"}


def _audit_svc(session: AsyncSession) -> PlatformAuditService | TenantAuditService:
    if session.sync_session.info.get("is_platform"):
        return PlatformAuditService(session)
    return TenantAuditService(session)


def _request_models(
    session: AsyncSession,
) -> tuple[type[Any], type[Any]]:
    if session.sync_session.info.get("is_platform"):
        return PlatformApprovalRequest, PlatformApprovalAction
    return TenantApprovalRequest, TenantApprovalAction


class ApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._req_cls, self._act_cls = _request_models(session)
        self._is_platform = bool(session.sync_session.info.get("is_platform"))

    async def submit(
        self,
        *,
        operation_type: str,
        payload: dict[str, Any],
        requested_by: uuid.UUID,
        required_approvals: int = 1,
        expires_at: datetime | None = None,
    ) -> ApprovalRequestMixin:
        """Create a pending request.

        ``required_approvals`` is a lower bound. The number is fixed here, for good:
        it is raised to the operation's own rule, and to two when the amount is above
        what the SACCO lets one person approve.
        """
        if operation_type not in approval_registry:
            raise ValueError(f"No executor registered for operation_type '{operation_type}'")
        if not self._is_platform:
            required_approvals = await self._required_approvals(
                operation_type, payload, required_approvals
            )

        request: ApprovalRequestMixin = cast(
            "ApprovalRequestMixin",
            self._req_cls(
                operation_type=operation_type,
                payload=payload,
                requested_by=requested_by,
                requested_at=datetime.now(UTC),
                required_approvals=required_approvals,
                status="pending",
                expires_at=expires_at,
            ),
        )
        self._session.add(request)
        await self._session.flush()

        await EventPublisher.publish(
            self._session,
            aggregate_type="approval_request",
            aggregate_id=request.id,
            event_type="ApprovalRequested",
            payload={"operation_type": operation_type, "requested_by": str(requested_by)},
        )
        await _audit_svc(self._session).record(
            table_name="approval_requests",
            record_id=request.id,
            operation="insert",
            actor_type="system",
            after_state={"status": "pending", "operation_type": operation_type},
        )
        from app.modules.maker_checker.notifications import notify_pending  # noqa: PLC0415

        await notify_pending(self._session, request)
        return request

    async def approve(
        self,
        *,
        request_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        comment: str | None = None,
    ) -> ApprovalRequestMixin:
        request = await self._get_pending(request_id)
        if actor_user_id == request.requested_by:
            metrics.maker_checker_self_reject.add(1)
            raise ValueError("Self-approval is forbidden")
        await self._require_may_decide(request, actor_user_id)
        await self._require_not_decided_yet(request, actor_user_id)

        action = self._act_cls(
            approval_request_id=request.id,
            actor_user_id=actor_user_id,
            action="approve",
            acted_at=datetime.now(UTC),
            comment=comment,
        )
        self._session.add(action)
        await self._session.flush()

        count = await self.approval_count(request.id)
        await self._record_decision(request, "approved", approvals=count)
        await EventPublisher.publish(
            self._session,
            aggregate_type="approval_request",
            aggregate_id=request.id,
            event_type="ApprovalGranted",
            payload={"actor_user_id": str(actor_user_id), "approval_count": count},
        )

        if count >= request.required_approvals:
            request.status = "approved"
            await self._execute(request)
            metrics.maker_checker_decisions.add(1, {"outcome": "approved"})
            from app.modules.maker_checker.notifications import (  # noqa: PLC0415
                notify_decided,
            )

            await notify_decided(self._session, request, approved=True, reason=None)

        return request

    async def reject(
        self,
        *,
        request_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        reason: str | None = None,
    ) -> ApprovalRequestMixin:
        request = await self._get_pending(request_id)
        if actor_user_id == request.requested_by:
            raise ValueError("Self-rejection is forbidden")
        await self._require_may_decide(request, actor_user_id)
        await self._require_not_decided_yet(request, actor_user_id)

        action = self._act_cls(
            approval_request_id=request.id,
            actor_user_id=actor_user_id,
            action="reject",
            acted_at=datetime.now(UTC),
            comment=reason,
        )
        self._session.add(action)
        request.status = "rejected"
        request.rejection_reason = reason
        metrics.maker_checker_decisions.add(1, {"outcome": "rejected"})
        await self._session.flush()
        await self._record_decision(request, "rejected", reason=reason)

        await EventPublisher.publish(
            self._session,
            aggregate_type="approval_request",
            aggregate_id=request.id,
            event_type="ApprovalRejected",
            payload={"actor_user_id": str(actor_user_id), "reason": reason},
        )
        from app.modules.maker_checker.notifications import notify_decided  # noqa: PLC0415

        await notify_decided(self._session, request, approved=False, reason=reason)
        return request

    async def cancel(
        self,
        *,
        request_id: uuid.UUID,
        requested_by: uuid.UUID,
    ) -> ApprovalRequestMixin:
        request = await self._get_pending(request_id)
        if request.requested_by != requested_by:
            raise ValueError("Only the maker can cancel their own request")

        action_count_result = await self._session.execute(
            select(func.count()).where(self._act_cls.approval_request_id == request.id)
        )
        if action_count_result.scalar_one() > 0:
            raise ValueError("Cannot cancel after a checker has acted — use reject instead")

        request.status = "cancelled"
        await self._session.flush()
        return request

    async def _record_decision(
        self, request: ApprovalRequestMixin, decision: str, **details: Any
    ) -> None:
        """Who decided what, in the audit log."""
        await _audit_svc(self._session).record_as_current_actor(
            table_name="approval_requests",
            record_id=request.id,
            operation="update",
            before_state={"status": "pending"},
            after_state={
                "decision": decision,
                "operation_type": request.operation_type,
                "required_approvals": request.required_approvals,
                **details,
            },
        )

    async def _required_approvals(
        self, operation_type: str, payload: dict[str, Any], asked: int
    ) -> int:
        read_terms = approval_terms_registry.get(operation_type)
        try:
            terms: ApprovalTerms = (
                await read_terms(self._session, payload) if read_terms else ApprovalTerms()
            )
            two = terms.amount is not None and await self.needs_two_approvers(terms.amount)
        except (ArithmeticError, LookupError, TypeError) as exc:
            # Only a hand-made request (POST /approvals) can get here.
            raise ValueError(f"The details of this '{operation_type}' request are wrong") from exc
        return max(asked, terms.minimum, 2 if two else 1)

    async def needs_two_approvers(self, amount: Decimal) -> bool:
        """Is ``amount`` above what this SACCO lets one person approve?"""
        limit = await self._session.scalar(select(ApprovalSettings.two_approver_amount))
        return limit is not None and amount > limit

    async def _require_may_decide(
        self, request: ApprovalRequestMixin, actor_user_id: uuid.UUID
    ) -> None:
        """Checked here, not only in the routes: this is the one place every decision
        passes through, and it reads the person's permissions as they are now."""
        if self._is_platform:
            return
        from app.modules.iam.permissions import PermissionDenied  # noqa: PLC0415
        from app.modules.iam.roles.access import permissions_of_id  # noqa: PLC0415

        needed = operation_type_permissions.get(request.operation_type)
        if needed is None:
            raise PermissionDenied(f"Nobody can approve '{request.operation_type}' requests.")
        if needed not in await permissions_of_id(self._session, actor_user_id):
            raise PermissionDenied.missing(needed)

    async def decided_by(self, actor_user_id: uuid.UUID) -> set[uuid.UUID]:
        """Pending requests this person has already approved."""
        return set(
            await self._session.scalars(
                select(self._act_cls.approval_request_id)
                .join(self._req_cls, self._req_cls.id == self._act_cls.approval_request_id)
                .where(
                    self._act_cls.actor_user_id == actor_user_id,
                    self._req_cls.status == "pending",
                )
            )
        )

    async def _require_not_decided_yet(
        self, request: ApprovalRequestMixin, actor_user_id: uuid.UUID
    ) -> None:
        if request.id in await self.decided_by(actor_user_id):
            raise ValueError("You have already approved this request. Someone else must decide.")

    async def find_pending(
        self, operation_type: str, payload_match: dict[str, Any]
    ) -> ApprovalRequestMixin | None:
        """An open request of this kind whose payload contains ``payload_match``."""
        row = await self._session.scalar(
            select(self._req_cls)
            .where(
                self._req_cls.operation_type == operation_type,
                self._req_cls.status == "pending",
                self._req_cls.payload.contains(payload_match),
            )
            .limit(1)
        )
        return cast("ApprovalRequestMixin | None", row)

    async def withdraw_pending(
        self, operation_type: str, payload_match: dict[str, Any], *, reason: str
    ) -> None:
        """Close an open request whose subject is gone, so nobody is asked to approve it.

        Unlike cancel(), it is not the maker's own act: the module that called the
        operation off does it, and any approvals already given fall with it.
        """
        waiting = await self.find_pending(operation_type, payload_match)
        if waiting is None:
            return
        request = await self._get_pending(waiting.id)
        request.status = "cancelled"
        request.rejection_reason = reason
        await self._session.flush()
        await _audit_svc(self._session).record_as_current_actor(
            table_name="approval_requests",
            record_id=request.id,
            operation="update",
            before_state={"status": "pending"},
            after_state={"status": "cancelled", "reason": reason},
        )

    async def _get_pending(self, request_id: uuid.UUID) -> ApprovalRequestMixin:
        # Locked, so two approvers acting at the same moment are counted one after
        # the other. Unlocked, each would count only itself and the request would
        # wait forever for an approval it already has.
        result = await self._session.execute(
            select(self._req_cls)
            .where(self._req_cls.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        request = result.scalar_one_or_none()
        if request is None:
            raise ValueError(f"Approval request {request_id} not found")
        row = cast("ApprovalRequestMixin", request)
        if row.status not in VALID_STATUSES_FOR_ACTION:
            raise ValueError(f"Request is in status '{row.status}', not 'pending'")
        return row

    async def count_pending(self) -> int:
        """Count approval requests awaiting a decision in the current scope.

        Schema-agnostic: counts platform or tenant requests depending on the
        session (per `_request_models`). Used by the dashboard "needs
        attention" panels.
        """
        result = await self._session.execute(
            select(func.count()).where(self._req_cls.status == "pending")
        )
        return int(result.scalar_one())

    async def approval_count(self, request_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count()).where(
                self._act_cls.approval_request_id == request_id,
                self._act_cls.action == "approve",
            )
        )
        return result.scalar_one()

    async def list_actions(self, request_id: uuid.UUID) -> list[Any]:
        result = await self._session.execute(
            select(self._act_cls)
            .where(self._act_cls.approval_request_id == request_id)
            .order_by(self._act_cls.acted_at.asc())
        )
        return list(result.scalars().all())

    async def _execute(self, request: Any) -> None:
        executor = approval_registry[request.operation_type]
        # Inject the request's id into the payload so executors can use it
        # for idempotency or for back-linking. Existing executors that ignore
        # the extra key are unaffected.
        enriched_payload = {**request.payload, "approval_request_id": str(request.id)}
        try:
            result = await executor(self._session, enriched_payload)
            request.status = "executed"
            request.executed_at = datetime.now(UTC)
            request.execution_result = result or {}
            await EventPublisher.publish(
                self._session,
                aggregate_type="approval_request",
                aggregate_id=request.id,
                event_type="ApprovalExecuted",
                payload={"operation_type": request.operation_type},
            )
        except ExecutionBlocked:
            raise
        except Exception as exc:
            request.status = "execution_failed"
            request.execution_result = {"error": str(exc)}
            _log.error(
                "maker_checker.execution_failed",
                request_id=str(request.id),
                operation_type=request.operation_type,
                error=str(exc),
            )
            await EventPublisher.publish(
                self._session,
                aggregate_type="approval_request",
                aggregate_id=request.id,
                event_type="ApprovalExecutionFailed",
                payload={"error": str(exc)},
            )


async def _run_expiry() -> None:
    from app.core.config import get_settings  # noqa: PLC0415

    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)

    try:
        # Expire platform requests
        async with factory() as session, session.begin():
            await session.execute(text("SET LOCAL search_path TO platform"))
            session.sync_session.info["is_platform"] = True
            await session.execute(
                update(PlatformApprovalRequest)
                .where(
                    PlatformApprovalRequest.status == "pending",
                    PlatformApprovalRequest.expires_at < now,
                )
                .values(status="expired")
            )

        # Expire per-tenant requests
        try:
            async with engine.connect() as conn:
                result = await conn.execute(
                    text("SELECT schema_name FROM platform.tenants WHERE is_active = true")
                )
                schemas = [row[0] for row in result.fetchall()]
        except Exception as exc:
            _log.warning("maker_checker.expiry.tenant_list_unavailable", error=str(exc))
            schemas = []

        import re  # noqa: PLC0415

        _SCHEMA_RE = re.compile(r"^tenant_[a-z0-9_]{1,40}$")
        for schema in schemas:
            if not _SCHEMA_RE.match(schema):
                _log.error("maker_checker.expiry.invalid_schema", schema=schema)
                continue
            async with factory() as session, session.begin():
                await session.execute(
                    text(f"SET LOCAL search_path TO {schema}, platform")  # noqa: S608
                )
                await session.execute(
                    update(TenantApprovalRequest)
                    .where(
                        TenantApprovalRequest.status == "pending",
                        TenantApprovalRequest.expires_at < now,
                    )
                    .values(status="expired")
                )
    finally:
        await engine.dispose()


@celery_app.task(name="app.modules.maker_checker.service.expire_approval_requests")  # type: ignore[misc]
def expire_approval_requests() -> None:
    asyncio.run(_run_expiry())
