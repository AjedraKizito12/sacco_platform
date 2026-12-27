"""Security hardening telemetry + incident log (platform schema).

`DependencyScanResult` is machine-written telemetry produced by the
`scan_dependencies` beat (and, for npm/pnpm, CI only — see the Phase 9 spec)
— no AuditableMixin, same reasoning as `BackupRun`
(app/platform_/ops/models.py).

`SecurityIncident` is a human-maintained record with meaningful status
transitions (open -> investigating -> resolved -> closed) edited by
CurrentAdmin — it uses AuditableMixin so every insert/update writes to
platform.audit_log (CLAUDE.md rule 8).
"""
from __future__ import annotations

import uuid
from datetime import datetime  # noqa: TC003 — runtime use by SQLAlchemy
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.audit.mixin import AuditableMixin
from app.core.db import Base


class DependencyScanResult(Base):
    __tablename__ = "dependency_scan_results"
    __table_args__ = (
        Index(
            "ix_dependency_scan_results_ecosystem_scanned_at",
            "ecosystem",
            text("scanned_at DESC"),
        ),
        {"schema": "platform"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ecosystem: Mapped[str] = mapped_column(Text, nullable=False)
    tool: Mapped[str] = mapped_column(Text, nullable=False)
    vulnerability_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    scanned_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )


class SecurityIncident(AuditableMixin, Base):
    __tablename__ = "security_incidents"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('low','medium','high','critical')",
            name="ck_security_incidents_severity",
        ),
        CheckConstraint(
            "status IN ('open','investigating','resolved','closed')",
            name="ck_security_incidents_status",
        ),
        {"schema": "platform"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    detected_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    created_by_platform_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform.platform_users.id"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
