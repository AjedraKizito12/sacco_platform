from __future__ import annotations

import uuid  # noqa: TC003 (uuid.UUID used in Mapped[] and as column type at runtime)
from datetime import datetime  # noqa: TC003 (used at runtime by SQLAlchemy)
from decimal import Decimal  # noqa: TC003

from sqlalchemy import (
    TIMESTAMP,
    UUID,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Numeric,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.audit.mixin import AuditableMixin
from app.core.db import Base
from app.modules.maker_checker.models.mixins import ApprovalActionMixin, ApprovalRequestMixin


class TenantApprovalRequest(ApprovalRequestMixin, Base):
    __tablename__ = "approval_requests"
    __table_args__ = ()


class TenantApprovalAction(ApprovalActionMixin, Base):
    __tablename__ = "approval_actions"
    __table_args__ = (
        UniqueConstraint(
            "approval_request_id",
            "actor_user_id",
            name="uq_tenant_approval_actions_no_double_vote",
        ),
    )
    approval_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("approval_requests.id"),
        nullable=False,
    )


class ApprovalSettings(AuditableMixin, Base):
    """The SACCO's own approval rules: at most one row. No row = nothing set."""

    __tablename__ = "approval_settings"
    __table_args__ = (
        UniqueConstraint("singleton", name="uq_approval_settings_singleton"),
        CheckConstraint("singleton", name="ck_approval_settings_singleton"),
        CheckConstraint("two_approver_amount >= 0", name="ck_approval_settings_amount"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    singleton: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )
    # A request above this needs two different approvers. NULL = off.
    two_approver_amount: Mapped[Decimal | None] = mapped_column(Numeric(19, 4), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
