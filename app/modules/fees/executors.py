"""Maker-checker executor for fee waivers.

Import this module at app startup to register it in approval_registry.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from app.modules.fees.service import WAIVE_OPERATION
from app.modules.fees.waivers import FeeWaiverService
from app.modules.maker_checker.registry import (
    ApprovalTerms,
    approval_executor,
    approval_terms,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@approval_executor(
    WAIVE_OPERATION,
    required_permission="fees.waive_approve",
    request_permission="fees.waive_request",
)  # type: ignore[misc]
async def execute_waiver(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    # A savepoint: ApprovalService records an unexpected failure and saves, which must
    # not save half a waiver with it.
    async with session.begin_nested():
        waived = await FeeWaiverService(session).execute(uuid.UUID(payload["approval_request_id"]))
    return {
        "waived_amount": str(waived.waived_amount),
        "journal_entry_id": str(waived.waiver_journal_entry_id),
    }


@approval_terms(WAIVE_OPERATION)  # type: ignore[misc]
async def terms_of_waiver(session: AsyncSession, payload: dict[str, Any]) -> ApprovalTerms:
    if not payload["reason"].strip():
        raise ValueError("Say why this fee is waived.")
    # What is owed according to the records, not what the request says.
    subject = await FeeWaiverService(session).check(uuid.UUID(payload["assessment_id"]))
    return ApprovalTerms(amount=subject.owed)
