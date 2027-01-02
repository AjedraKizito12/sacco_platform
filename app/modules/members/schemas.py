from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.kyc.schemas import KycCompletionOut
from app.modules.members.models import KycSubmission

Gender = Literal["male", "female", "other"]
IdDocumentType = Literal["national_id", "passport", "driving_license"]


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


# A form sends "" for a box left empty. Stored as "", the second member without
# an email or national ID would clash with the first on the unique columns.
OptionalText = Annotated[str | None, BeforeValidator(_blank_to_none)]


# ── Request schemas ───────────────────────────────────────────────────────────

class MemberIn(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=200)
    date_of_birth: date
    gender: Gender
    phone: OptionalText = None
    email: OptionalText = None
    physical_address: OptionalText = None
    national_id_number: OptionalText = None
    id_document_type: IdDocumentType | None = None
    id_document_number: OptionalText = None
    id_issued_date: date | None = None
    id_expiry_date: date | None = None


class StatusChangeIn(BaseModel):
    new_status: Literal["active", "suspended", "exited"]
    reason: str | None = None
    idempotency_key: str = Field(..., min_length=1, max_length=200)


# ── Correcting details ────────────────────────────────────────────────────────

Phone = Annotated[
    str | None,
    Field(pattern=r"^\+?[0-9\s-]{7,20}$"),
    BeforeValidator(lambda v: _blank_to_none(v.strip()) if isinstance(v, str) else v),
]


def _short(limit: int) -> Any:
    return Annotated[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=limit)] | None,
        BeforeValidator(_blank_to_none),
    ]


class ContactValues(BaseModel):
    """Details staff may correct at once. Only the fields sent are changed."""

    model_config = ConfigDict(extra="forbid")

    gender: Gender = "other"
    phone: Phone = None
    physical_address: _short(500) = None  # type: ignore[valid-type]
    next_of_kin_name: _short(200) = None  # type: ignore[valid-type]
    next_of_kin_phone: Phone = None
    occupation: _short(200) = None  # type: ignore[valid-type]


class IdentityValues(BaseModel):
    """Who the member is and how they sign in: changed only with approval."""

    model_config = ConfigDict(extra="forbid")

    full_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] = ""
    date_of_birth: date = date.min
    national_id_number: _short(50) = None  # type: ignore[valid-type]
    id_document_type: IdDocumentType | None = None
    id_document_number: _short(50) = None  # type: ignore[valid-type]
    id_issued_date: date | None = None
    id_expiry_date: date | None = None
    # Kept in small letters, as the sign-in form sends it.
    email: Annotated[
        EmailStr | None,
        BeforeValidator(_blank_to_none),
        AfterValidator(lambda v: v.lower() if v else None),
    ] = None

    @field_validator("date_of_birth", "id_issued_date")
    @classmethod
    def _not_in_the_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("can't be in the future")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def _plausible(cls, value: date) -> date:
        if value.year < 1900:
            raise ValueError("must be 1900 or later")
        return value


class _SeenValues(BaseModel):
    """The values on the person's screen, so an edit never overwrites a newer one."""

    model_config = ConfigDict(extra="forbid")

    seen: dict[str, str | None]

    @model_validator(mode="after")
    def _seen_covers_values(self) -> Any:
        fields = self.values.model_fields_set  # type: ignore[attr-defined]
        if not fields or fields - self.seen.keys():
            raise ValueError("send at least one value, and what was seen for each")
        return self


class MemberEditIn(_SeenValues):
    values: ContactValues


class IdentityChangeIn(_SeenValues):
    values: IdentityValues
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)
    ]
    idempotency_key: str = Field(..., min_length=8, max_length=200)


# ── Response schemas ──────────────────────────────────────────────────────────

class MemberOut(BaseModel):
    id: uuid.UUID
    member_number: str
    full_name: str
    date_of_birth: date
    gender: str
    phone: str | None
    email: str | None
    physical_address: str | None
    national_id_number: str | None
    id_document_type: str | None
    id_document_number: str | None
    id_issued_date: date | None
    id_expiry_date: date | None
    next_of_kin_name: str | None
    next_of_kin_phone: str | None
    occupation: str | None
    status: str
    portal_enabled: bool
    joined_at: date | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MemberEditOut(BaseModel):
    member: MemberOut
    # Member numbers of others with the same phone: a note, not a refusal.
    same_phone: list[str]


class StatusChangeOut(BaseModel):
    approval_request_id: uuid.UUID
    status: str


class MemberKycOut(BaseModel):
    """Operator view: one member's KYC completion (values come from GET /members/{id})."""

    member_id: uuid.UUID
    completion: KycCompletionOut


class MemberKycValues(BaseModel):
    """The 11 editable (non-locked) member KYC fields — one shape for
    proposed snapshots, current values, and the member self view."""

    phone: str | None = None
    email: str | None = None
    physical_address: str | None = None
    national_id_number: str | None = None
    id_document_type: IdDocumentType | None = None
    id_document_number: str | None = None
    id_issued_date: date | None = None
    id_expiry_date: date | None = None
    next_of_kin_name: str | None = None
    next_of_kin_phone: str | None = None
    occupation: str | None = None

    model_config = {"from_attributes": True}


class KycSubmissionIn(MemberKycValues):
    """Proposed values — the FULL intended state of the editable fields.

    An omitted/None field clears the member value at approve time (the
    portal form prefills current values, so a blank is intentional).
    """

    phone: OptionalText = None
    email: OptionalText = None
    physical_address: OptionalText = None
    national_id_number: OptionalText = None
    id_document_number: OptionalText = None
    next_of_kin_name: OptionalText = None
    next_of_kin_phone: OptionalText = None
    occupation: OptionalText = None


class KycSubmissionOut(BaseModel):
    id: uuid.UUID
    member_id: uuid.UUID
    status: str
    submitted_at: datetime
    reviewed_at: datetime | None
    rejection_reason: str | None
    proposed: MemberKycValues

    @classmethod
    def from_row(cls, s: KycSubmission) -> KycSubmissionOut:
        return cls(
            id=s.id,
            member_id=s.member_id,
            status=s.status,
            submitted_at=s.submitted_at,
            reviewed_at=s.reviewed_at,
            rejection_reason=s.rejection_reason,
            proposed=MemberKycValues.model_validate(s),
        )


class KycSubmissionListItemOut(BaseModel):
    id: uuid.UUID
    member_id: uuid.UUID
    member_number: str
    full_name: str
    status: str
    submitted_at: datetime


class KycSubmissionDetailOut(BaseModel):
    submission: KycSubmissionOut
    member_number: str
    full_name: str
    current: MemberKycValues


class KycRejectIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class MemberSelfKycOut(BaseModel):
    """Member self view: completion + current values + latest submission."""

    completion: KycCompletionOut
    values: MemberKycValues
    latest_submission: KycSubmissionOut | None
