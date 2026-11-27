from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

ExportTypeLiteral = Literal[
    "savings_statement", "loan_statement", "share_statement", "full_record"
]
FormatLiteral = Literal["pdf", "xlsx", "csv"]


class ExportRequestIn(BaseModel):
    export_type: ExportTypeLiteral
    format: FormatLiteral
    from_date: date | None = None
    to_date: date | None = None

    @model_validator(mode="after")
    def _range(self) -> ExportRequestIn:
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError("from_date must be on or before to_date")
        return self


class MemberExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    member_id: uuid.UUID
    export_type: str
    format: str
    status: str
    file_name: str | None
    file_size_bytes: int | None
    available_until: datetime | None
    failure_reason: str | None
    created_at: datetime
    completed_at: datetime | None
