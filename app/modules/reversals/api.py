from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException

from app.core.db import TenantDB
from app.modules.iam.dependencies import Staff, needs
from app.modules.ledger.reversible import CannotReverse, NothingToReverse
from app.modules.reversals.schemas import ReversalIn, ReversalRequestOut
from app.modules.reversals.service import ReversalService

router = APIRouter(prefix="/reversals", tags=["reversals"])


@router.post("", response_model=ReversalRequestOut, status_code=202)
async def request_reversal(
    body: ReversalIn, session: TenantDB, user: Annotated[Staff, needs("reversals.request")]
) -> ReversalRequestOut:
    """Ask for a payment to be reversed. Somebody else approves it under /approvals."""
    try:
        request = await ReversalService(session).request(
            kind=body.kind,
            transaction_id=body.transaction_id,
            reason=body.reason,
            requested_by=user.id,
            idempotency_key=body.idempotency_key,
        )
    except NothingToReverse as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CannotReverse as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ReversalRequestOut(approval_request_id=request.id, status=request.status)
