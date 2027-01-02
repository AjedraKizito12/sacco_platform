"""Maker-checker executors for member lifecycle operations."""
from __future__ import annotations

import contextlib
import uuid
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.maker_checker.registry import approval_executor


@approval_executor(
    "members.change_status",
    required_permission="members.status_approve",
    request_permission="members.status_request",
)  # type: ignore[misc]
async def execute_change_status(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Executor: called by ApprovalService.approve() when quorum is met.

    payload keys (all strings — JSON round-tripped through JSONB):
        member_id: str (UUID)
        new_status: str
        changed_by: str (UUID)
        reason: str | None
        idempotency_key: str
    """
    from app.core.outbox.publisher import EventPublisher
    from app.modules.maker_checker.service import ApprovalService
    from app.modules.members.details import IDENTITY_OPERATION
    from app.modules.members.service import MemberService

    member_id = uuid.UUID(payload["member_id"])
    new_status = payload["new_status"]

    if new_status == "exited":
        # Before the member's row, in the order an approval of that request takes them.
        # ValueError: it was decided a moment ago, so there is nothing to withdraw.
        with contextlib.suppress(ValueError):
            await ApprovalService(session).withdraw_pending(
                IDENTITY_OPERATION, {"member_id": str(member_id)}, reason="The member has left."
            )

    svc = MemberService(session)
    member = await svc.get_member(member_id)

    old_status = member.status
    member.status = new_status

    if new_status == "active" and member.joined_at is None:
        member.joined_at = date.today()

    await session.flush()

    # Publish domain event so fee engine and other consumers can react.
    if new_status == "active":
        await EventPublisher.publish(
            session,
            aggregate_type="member",
            aggregate_id=member_id,
            event_type="MemberActivated",
            payload={
                "member_id": str(member_id),
                "member_number": member.member_number,
                "activated_at": member.joined_at.isoformat() if member.joined_at else None,
            },
        )

    return {
        "member_id": str(member_id),
        "old_status": old_status,
        "new_status": new_status,
    }


@approval_executor(
    "members.change_identity",
    required_permission="members.identity_approve",
    request_permission="members.identity_request",
)  # type: ignore[misc]
async def execute_change_identity(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    from app.modules.members.details import MemberDetailsService

    fields = await MemberDetailsService(session).execute(
        uuid.UUID(payload["approval_request_id"])
    )
    return {"member_id": payload["member_id"], "changed": fields}
