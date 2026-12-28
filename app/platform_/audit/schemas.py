"""Pydantic types for the audit-log query endpoints."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, field_validator

# What the platform may read in a SACCO's log. Everything else (members, their
# sign-ins, KYC, accounts, loans) shows who did what and when, not the data.
# A new table is hidden until someone adds it here.
_PLATFORM_READABLE_TABLES = frozenset(
    {"tenant_users", "tenant_sessions", "organization_profile", "support_access"}
)
_STAFF_ACTORS = frozenset({"tenant_user", "platform_user", "system"})


class AuditEntryOut(BaseModel):
    id: uuid.UUID
    table_name: str
    record_id: uuid.UUID
    operation: str
    actor_type: str
    actor_id: uuid.UUID | None
    actor_label: str | None
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    occurred_at: datetime
    request_id: str | None
    impersonation_id: uuid.UUID | None = None
    # True when the platform view left out this row's before/after data.
    details_hidden: bool = False

    model_config = {"from_attributes": True}

    @field_validator("before_state", "after_state")
    @classmethod
    def _drop_password_hash(cls, state: dict[str, Any] | None) -> dict[str, Any] | None:
        # Rows written before hashes were kept out of the log still hold them.
        if state is None:
            return None
        return {k: v for k, v in state.items() if k != "hashed_password"}

    def for_platform(self) -> AuditEntryOut:
        """This row of a SACCO's log as a platform user may see it."""
        hidden = self.table_name not in _PLATFORM_READABLE_TABLES
        return self.model_copy(
            update={
                "actor_label": self.actor_label if self.actor_type in _STAFF_ACTORS else None,
                "before_state": None if hidden else self.before_state,
                "after_state": None if hidden else self.after_state,
                "details_hidden": hidden,
            }
        )


class AuditLogPage(BaseModel):
    items: list[AuditEntryOut]
    total: int
    page: int
    page_size: int
