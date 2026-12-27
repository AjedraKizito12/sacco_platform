"""Pydantic schemas for the Phase 9 security module."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

IncidentSeverity = Literal["low", "medium", "high", "critical"]
IncidentStatus = Literal["open", "investigating", "resolved", "closed"]


class DependencyScanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ecosystem: str
    tool: str
    vulnerability_count: int
    findings: list[dict[str, Any]]
    scanned_at: datetime
    created_at: datetime


class SecurityIncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    severity: IncidentSeverity
    status: IncidentStatus
    description: str
    detected_at: datetime
    resolved_at: datetime | None
    created_by_platform_user_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class SecurityIncidentCreateIn(BaseModel):
    title: str = Field(min_length=1)
    severity: IncidentSeverity
    description: str = Field(min_length=1)
    detected_at: datetime


class SecurityIncidentUpdateIn(BaseModel):
    status: IncidentStatus | None = None
    description: str | None = Field(default=None, min_length=1)
    resolved_at: datetime | None = None
