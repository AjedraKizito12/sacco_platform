"""Security hardening telemetry + incident log tables.

Revision: 016
Depends on: 015
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID

from alembic import op

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dependency_scan_results",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("ecosystem", sa.Text(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("vulnerability_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("findings", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("scanned_at", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("created_at", TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        schema="platform",
    )
    op.create_index(
        "ix_dependency_scan_results_ecosystem_scanned_at",
        "dependency_scan_results",
        ["ecosystem", sa.text("scanned_at DESC")],
        schema="platform",
    )

    op.create_table(
        "security_incidents",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("detected_at", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("resolved_at", TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_by_platform_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("platform.platform_users.id"),
            nullable=False,
        ),
        sa.Column("created_at", TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "updated_at",
            TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "severity IN ('low','medium','high','critical')",
            name="ck_security_incidents_severity",
        ),
        sa.CheckConstraint(
            "status IN ('open','investigating','resolved','closed')",
            name="ck_security_incidents_status",
        ),
        schema="platform",
    )


def downgrade() -> None:
    op.drop_table("security_incidents", schema="platform")
    op.drop_table("dependency_scan_results", schema="platform")
