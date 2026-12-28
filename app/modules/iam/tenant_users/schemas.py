"""Pydantic schemas for staff accounts: /staff and /platform/tenants/{id}/users."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class StaffUserCreateIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    is_admin: bool = False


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

    model_config = {"from_attributes": True}


class StaffUserCreateOut(BaseModel):
    user: StaffUserOut
    password_reset_token: str  # one-time; handed over by whoever issued it
    password_reset_expires_in: int  # seconds


class PasswordResetOut(BaseModel):
    user_id: uuid.UUID
    password_reset_token: str
    password_reset_expires_in: int
