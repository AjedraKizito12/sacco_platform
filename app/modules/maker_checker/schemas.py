import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SubmitApprovalRequest(BaseModel):
    operation_type: str
    payload: dict[str, Any]
    required_approvals: int = Field(default=1, ge=1, le=10)
    expires_at: datetime | None = None


class ApprovalActionRequest(BaseModel):
    comment: str | None = None


class RejectRequest(BaseModel):
    reason: str | None = None


class ApprovalActionOut(BaseModel):
    id: uuid.UUID
    actor_user_id: uuid.UUID
    action: str
    acted_at: datetime
    comment: str | None

    model_config = {"from_attributes": True}


class ApprovalRequestOut(BaseModel):
    id: uuid.UUID
    operation_type: str
    payload: dict[str, Any]
    requested_by: uuid.UUID
    requested_at: datetime
    required_approvals: int
    current_approvals: int = 0
    # SACCO staff only: may the caller approve or reject this one now?
    can_decide: bool = False
    status: str
    expires_at: datetime | None
    executed_at: datetime | None
    execution_result: dict[str, Any] | None
    rejection_reason: str | None

    model_config = {"from_attributes": True}


class ApprovalRequestDetailOut(ApprovalRequestOut):
    actions: list[ApprovalActionOut] = []


class ApprovalSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None switches the rule off.
    two_approver_amount: Decimal | None = Field(ge=0, max_digits=19, decimal_places=4)


class ApprovalSettingsOut(BaseModel):
    two_approver_amount: Decimal | None
