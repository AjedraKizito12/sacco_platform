from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field

from app.modules.reversals.schemas import ReversalFields

ChargingStatus = Literal["not_confirmed", "starts_later", "charging", "off"]


class FeeTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str | None
    applicable_to: str
    amount_kind: str
    amount: Decimal
    percentage_basis: str | None
    percentage_rate: Decimal | None
    currency: str
    trigger_kind: str
    event_name: str | None
    schedule_config: dict[str, Any] | None
    charging_starts_on: date | None
    gl_income_account_code: str
    gl_receivable_account_code: str
    is_active: bool
    requires_collection: bool

    @computed_field  # type: ignore[prop-decorator]
    @property
    def charging_status(self) -> ChargingStatus | None:
        """What the daily job does with this fee; None when it has no schedule."""
        if self.trigger_kind != "schedule":
            return None
        if not self.is_active:
            return "off"
        if self.charging_starts_on is None:
            return "not_confirmed"
        return "starts_later" if self.charging_starts_on > date.today() else "charging"


class FeeChargingPreviewOut(BaseModel):
    """What the first scheduled run would charge if it started on this date."""

    model_config = ConfigDict(from_attributes=True)

    first_charge_on: date
    period_start: date
    period_end: date
    next_charge_on: date
    # Members are charged on the first date and again within 60 days.
    next_charge_soon: bool
    active_members: int
    members_to_charge: int
    amount_each: Decimal
    total: Decimal
    currency: str


class FeeChargingConfirmIn(BaseModel):
    starts_on: date


class FeeTypeCreateIn(BaseModel):
    # Leave out: the system makes one from the name.
    code: str | None = None
    name: str
    description: str | None = None
    applicable_to: str
    amount_kind: str = "fixed"
    amount: Decimal
    currency: str
    trigger_kind: str
    event_name: str | None = None
    schedule_config: dict[str, Any] | None = None
    gl_income_account_code: str
    gl_receivable_account_code: str
    requires_collection: bool = False


class FeeTypePatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    amount: Decimal | None = None
    is_active: bool | None = None
    requires_collection: bool | None = None


class FeeAssessmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fee_type_id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    period_start: date
    period_end: date | None
    amount: Decimal
    currency: str
    status: str
    assessed_at: datetime
    due_at: datetime | None
    paid_at: datetime | None
    waived_by: uuid.UUID | None
    waiver_reason: str | None
    # What was forgiven; less than ``amount`` when part had been paid.
    waived_amount: Decimal | None
    waived_at: datetime | None
    waiver_journal_entry_id: uuid.UUID | None
    journal_entry_id: uuid.UUID


class FeeAssessmentCreateIn(BaseModel):
    fee_type_id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    period_start: date
    period_end: date | None = None


class FeeCollectionOut(ReversalFields):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fee_assessment_id: uuid.UUID
    amount: Decimal
    collected_at: datetime
    method: str
    collected_by: uuid.UUID
    journal_entry_id: uuid.UUID
    idempotency_key: str


class FeeCollectionCreateIn(BaseModel):
    fee_assessment_id: uuid.UUID
    amount: Decimal
    method: str  # cash | journal_voucher  (savings_deduction is auto only)
    contra_account_id: uuid.UUID  # required for cash/journal_voucher
    idempotency_key: str


class FeeAssessmentDetailOut(FeeAssessmentOut):
    collections: list[FeeCollectionOut] = []
    owed: Decimal = Decimal("0")
    # A waiver waiting for approval. While there is one, no other can be asked for.
    waiver_request_id: uuid.UUID | None = None
    can_waive: bool = False


class MemberFeeOut(FeeAssessmentOut):
    """A member's own fee, or a penalty on one of their loans."""

    fee_name: str
    # Set for a penalty.
    loan_reference: str | None = None
    owed: Decimal


class FeeWaiverIn(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
    idempotency_key: str = Field(..., min_length=1, max_length=200)


class FeeWaiverRequestOut(BaseModel):
    approval_request_id: uuid.UUID
    status: str
