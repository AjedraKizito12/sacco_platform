# app/modules/credit/schemas.py
"""Pydantic v2 schemas for the credit module.

Organised by sub-resource. Additional schemas are appended in subsequent
sub-plans: applications (03), disbursement (04), repayment (07), write-off (10).
"""
from __future__ import annotations

import uuid  # noqa: TC003
from datetime import date, datetime  # noqa: TC003
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.modules.reversals.schemas import ReversalFields

# ── Loan Products ─────────────────────────────────────────────────────────────


class LoanProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    interest_method: str
    annual_interest_rate: Decimal
    repayment_frequency: str
    max_term_periods: int
    min_amount: Decimal
    max_amount: Decimal
    required_approvals: int
    disbursement_destinations: list[str]
    repayment_allocation: str
    gl_principal_receivable_code: str
    gl_interest_receivable_code: str
    gl_interest_income_code: str
    gl_loan_loss_expense_code: str | None
    penalty_fee_type_code: str | None
    write_off_threshold: Decimal
    required_guarantors: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class LoanProductCreateIn(BaseModel):
    name: str
    description: str | None = None
    interest_method: str
    annual_interest_rate: Decimal
    repayment_frequency: str
    max_term_periods: int
    min_amount: Decimal
    max_amount: Decimal
    required_approvals: int = 1
    disbursement_destinations: list[str]
    repayment_allocation: str = "INTEREST_PRINCIPAL"
    gl_principal_receivable_code: str
    gl_interest_receivable_code: str
    gl_interest_income_code: str
    gl_loan_loss_expense_code: str | None = None
    penalty_fee_type_code: str | None = None
    write_off_threshold: Decimal = Decimal("0")
    required_guarantors: int = Field(default=0, ge=0, le=20)


class LoanProductPatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    penalty_fee_type_code: str | None = None
    write_off_threshold: Decimal | None = None
    required_guarantors: int | None = Field(default=None, ge=0, le=20)


class MemberLoanProductOut(BaseModel):
    """Slim product view for member self-service (no GL / approval config)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    interest_method: str
    annual_interest_rate: Decimal
    repayment_frequency: str
    max_term_periods: int
    min_amount: Decimal
    max_amount: Decimal


class MemberLoanApplicationIn(BaseModel):
    """Member self-service application. member_id, destination, and the
    idempotency key are supplied server-side — never by the client body."""

    loan_product_id: uuid.UUID
    requested_amount: Decimal = Field(gt=0)
    requested_term_periods: int = Field(ge=1)
    purpose: str | None = Field(default=None, max_length=500)


# ── Application schemas ───────────────────────────────────────────────────────


class LoanApplicationCreateIn(BaseModel):
    loan_product_id: uuid.UUID
    member_id: uuid.UUID
    requested_amount: Decimal
    requested_term_periods: int
    purpose: str | None = None
    disbursement_destination: str
    disbursement_account_id: uuid.UUID | None = None
    idempotency_key: str


class LoanApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    loan_product_id: uuid.UUID
    member_id: uuid.UUID
    requested_amount: Decimal
    requested_term_periods: int
    approved_amount: Decimal | None
    approved_term_periods: int | None
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    purpose: str | None
    disbursement_destination: str
    disbursement_account_id: uuid.UUID | None
    status: str
    rejection_reason: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    approval_request_id: uuid.UUID | None
    idempotency_key: str
    created_at: datetime
    updated_at: datetime


class LoanApplicationApproveIn(BaseModel):
    comment: str | None = None


class LoanApplicationRejectIn(BaseModel):
    reason: str | None = None


class LoanApplicationCancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


# ── Disbursement schemas ──────────────────────────────────────────────────────


class LoanInstallmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    loan_id: uuid.UUID
    period_number: int
    due_date: date
    principal_due: Decimal
    interest_due: Decimal
    total_due: Decimal
    principal_paid: Decimal
    interest_paid: Decimal
    status: str
    paid_at: datetime | None


class LoanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    loan_reference: str
    loan_application_id: uuid.UUID
    loan_product_id: uuid.UUID
    member_id: uuid.UUID
    status: str
    principal_amount: Decimal
    outstanding_principal: Decimal
    accrued_interest: Decimal
    accrued_penalties: Decimal
    annual_interest_rate: Decimal
    interest_method: str
    repayment_frequency: str
    term_periods: int
    disbursement_destination: str
    first_repayment_due: date | None
    maturity_date: date | None
    disbursed_at: datetime | None
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_owed(self) -> Decimal:
        """What settles the loan today: principal, interest and penalties."""
        return self.outstanding_principal + self.accrued_interest + self.accrued_penalties


class DisburseIn(BaseModel):
    idempotency_key: str
    # Payout account chosen by the disbursing operator — only when the
    # application has none (member-submitted applications never do). A savings
    # account id for member_savings, a GL account id for cash/internal_gl.
    disbursement_account_id: uuid.UUID | None = None


class PayoutRequestedOut(BaseModel):
    approval_request_id: uuid.UUID


# ── Repayment schemas ─────────────────────────────────────────────────────────


class LoanRepaymentCreateIn(BaseModel):
    amount: Decimal = Field(gt=Decimal("0"))
    payment_account_id: uuid.UUID
    narration: str | None = None
    idempotency_key: str
    savings_account_id: uuid.UUID | None = None

    model_config = ConfigDict(from_attributes=True)


class LoanRepaymentOut(ReversalFields):
    id: uuid.UUID
    loan_id: uuid.UUID
    amount: Decimal
    principal_applied: Decimal
    interest_applied: Decimal
    penalties_applied: Decimal
    overpayment: Decimal
    payment_account_id: uuid.UUID
    journal_entry_id: uuid.UUID
    posted_by: uuid.UUID
    narration: str | None
    idempotency_key: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ── Write-off schemas ─────────────────────────────────────────────────────────


class WriteOffIn(BaseModel):
    amount: Decimal = Field(gt=Decimal("0"))
    reason: str
    idempotency_key: str
    # None: the loan's own loan-loss account, else the only one in the ledger.
    loan_loss_account_code: str | None = None

    model_config = ConfigDict(from_attributes=True)


class WriteOffOut(BaseModel):
    direct: bool
    approval_request_id: uuid.UUID | None
    journal_entry_id: uuid.UUID | None

    model_config = ConfigDict(from_attributes=True)


# ── Write-Off Recovery schemas ───────────────────────────────────────────────


class LoanRecoveryIn(BaseModel):
    amount: Decimal = Field(gt=Decimal("0"))
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=200)


class LoanRecoveryOut(BaseModel):
    journal_entry_id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)


# ── Guarantor schemas ─────────────────────────────────────────────────────────


class GuarantorNominateIn(BaseModel):
    guarantor_member_ids: list[uuid.UUID]


class GuarantorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    loan_application_id: uuid.UUID
    guarantor_member_id: uuid.UUID
    guaranteed_amount: Decimal
    status: str
    consented_at: datetime | None = None


class GuarantorDetailOut(GuarantorOut):
    """A guarantor as staff see one. ``covered`` and ``problem`` are null once
    the answer no longer matters: they declined, or the application is closed."""

    name: str
    member_number: str | None
    covered: bool | None = None
    problem: str | None = None


class GuarantorCheckOut(BaseModel):
    """Whether an application's guarantors let it be approved or paid out."""

    required: int
    # Places nobody holds: never filled, or given up by somebody who declined.
    open_places: int
    # Why it can't go ahead, naming guarantors. Null when nothing is missing.
    reason: str | None
    guarantors: list[GuarantorDetailOut]


class GuarantorConsentIn(BaseModel):
    """The acting member_id is passed by the caller (resolved from X-Actor-ID header)."""
    guarantor_member_id: uuid.UUID


# ── Payroll batch schemas ─────────────────────────────────────────────────────


class PayrollRowIn(BaseModel):
    member_id: str
    amount: Decimal


class PayrollBatchJsonIn(BaseModel):
    rows: list[PayrollRowIn]
    clearing_account_id: uuid.UUID
    idempotency_key: str


class PayrollBatchLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    raw_member_ref: str
    member_id: uuid.UUID | None
    loan_id: uuid.UUID | None
    amount: Decimal
    status: str
    error_reason: str | None


class PayrollBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    reference: str
    status: str
    total_rows: int
    matched_rows: int
    unmatched_rows: int
    total_amount: Decimal
    source_format: str
    approval_request_id: uuid.UUID | None


# ── Restructuring schemas ─────────────────────────────────────────────────────


class RestructureIn(BaseModel):
    restructuring_type: str  # 'term_extension' | 'payment_holiday'
    periods_added: int
    reason: str
    idempotency_key: str


class RestructuringOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    loan_id: uuid.UUID
    restructuring_type: str
    periods_added: int
    new_term_periods: int
    new_maturity_date: date
    reason: str
    executed_at: datetime


# ── Loan Statement ────────────────────────────────────────────────────────────


class StatementLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    date: date
    line_type: str
    description: str
    debit: Decimal
    credit: Decimal
    running_balance: Decimal


class LoanStatementOut(BaseModel):
    loan_id: uuid.UUID
    from_date: date | None
    to_date: date | None
    lines: list[StatementLineOut]
