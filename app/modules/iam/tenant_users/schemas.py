"""Pydantic schemas for staff accounts: /staff and /platform/tenants/{id}/users."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.iam.roles.schemas import RoleRef


class StaffUserCreateIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    is_admin: bool = False
    role_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class StaffUserPatchIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    is_active: bool | None = None
    is_admin: bool | None = None


class AdminUserCreateIn(BaseModel):
    """Platform side: always creates a SACCO admin, so there is no role field.
    Unknown fields are refused, or ``is_admin: false`` would silently make one."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)


class AdminUserPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    is_active: bool | None = None


class StaffUserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    is_admin: bool
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # Filled by /staff only; the platform sees admins, not a SACCO's roles.
    roles: list[RoleRef] = []

    model_config = {"from_attributes": True}


class StaffUserCreateOut(BaseModel):
    user: StaffUserOut
    # The person gets their link by email. False = this system sends no email.
    password_email_on: bool


class PasswordResetOut(BaseModel):
    user_id: uuid.UUID
    password_email_on: bool
