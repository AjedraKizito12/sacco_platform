"""What has to happen when the email a member signs in with changes."""
from __future__ import annotations

import uuid  # noqa: TC003
from typing import TYPE_CHECKING

from sqlalchemy import text

from app.core.audit.service import TenantAuditService
from app.modules.iam.reset_links import end_all
from app.modules.iam.sessions.models import MemberSession
from app.modules.iam.sessions.service import SessionService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def sign_in_email_changed(
    db: AsyncSession, member_id: uuid.UUID, old_email: str | None
) -> None:
    """Call in the transaction that changes ``members.email``, with the member locked.

    Signs the member out everywhere, ends password links and codes not yet used (they
    may sit in the old inbox), and tells the old address. The password stays.
    """
    ended = await SessionService(db=db, model_cls=MemberSession).revoke_all_for_user(member_id)
    await end_all(kind="member", user_id=member_id)
    # Under the name of whoever did it: the member didn't.
    await TenantAuditService(db).record_as_current_actor(
        table_name="members",
        record_id=member_id,
        operation="sign_in_email_changed",
        after_state={"sessions_ended": ended},
    )
    if old_email is None:
        return
    from app.core.notifications.service import NotificationService  # noqa: PLC0415

    name = await db.scalar(
        text("SELECT name FROM platform.tenants WHERE schema_name = current_schema()")
    )
    await NotificationService(db, platform=False).publish(
        event_code="member_email_changed",
        recipient_kind="member",
        recipient_user_id=member_id,
        recipient_email=old_email,
        context={"sacco_name": str(name or "your SACCO")},
    )
