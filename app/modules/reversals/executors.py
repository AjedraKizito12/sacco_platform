"""Maker-checker executor for reversals.

Import this module at app startup to register it in approval_registry.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from app.modules.maker_checker.registry import (
    ApprovalTerms,
    approval_executor,
    approval_terms,
)
from app.modules.reversals.service import OPERATION, ReversalService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@approval_executor(
    OPERATION,
    required_permission="reversals.approve",
    request_permission="reversals.request",
)  # type: ignore[misc]
async def execute_reversal(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    # A savepoint: ApprovalService records an unexpected failure and saves, which must
    # not save half a reversal with it.
    async with session.begin_nested():
        done = await ReversalService(session).execute(uuid.UUID(payload["approval_request_id"]))
    return {
        "reversal_id": str(done.transaction_id),
        "journal_entry_id": str(done.journal_entry_id),
    }


@approval_terms(OPERATION)  # type: ignore[misc]
async def terms_of_reversal(session: AsyncSession, payload: dict[str, Any]) -> ApprovalTerms:
    if not payload["reason"].strip():
        raise ValueError("Say why this must be reversed.")
    # The recorded amount, not the one in the request.
    subject = await ReversalService(session).check(
        payload["kind"], uuid.UUID(payload["transaction_id"])
    )
    return ApprovalTerms(amount=subject.amount)
