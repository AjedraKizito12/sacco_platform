"""Pydantic schemas for staff roles."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RoleRef(BaseModel):
    id: uuid.UUID
    name: str

    model_config = {"from_attributes": True}


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=300)
    permissions: list[str] = Field(max_length=200)


class RolePatchIn(BaseModel):
    """Fields left out stay as they are."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=300)
    permissions: list[str] | None = Field(default=None, max_length=200)


class RoleOut(RoleRef):
    description: str | None
    permissions: list[str]
    holders: int
    created_at: datetime
    updated_at: datetime


class PermissionOut(BaseModel):
    key: str
    label: str
    kind: str
    needs: list[str]
    admin_only: bool
    held_by_admin: bool


class PermissionAreaOut(BaseModel):
    key: str
    label: str
    permissions: list[PermissionOut]


class UserRolesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_ids: list[uuid.UUID] = Field(max_length=50)
