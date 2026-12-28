"""Support access is granted by the SACCO: platform.support_access_requests.

A platform user asks, the SACCO's admin approves or rejects. Platform approval
requests of the old kind can no longer run, so pending ones are cancelled.
Also seeds the two notices that go with it (rows frozen here; on a fresh
database migration 011 has already seeded them).

Revision: 019
Depends on: 018
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID

from alembic import op

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None

_TEMPLATES: list[dict[str, Any]] = [
    {
        "code": "support_access_requested",
        "subject_template": "Platform support is asking to view your SACCO",
        "body_text": (
            "{{ requested_by }} from platform support is asking to view your SACCO's "
            "records. Reason: {{ reason }}\n\n"
            "Nothing is shared unless you approve it on the Support access page. "
            "Access is view-only and lasts {{ minutes }} minutes."
        ),
        "variables": {
            "requested_by": "platform user's name",
            "reason": "reason given",
            "minutes": "length of access",
        },
    },
    {
        "code": "platform_admin_change",
        "subject_template": "The platform {{ change }} a SACCO admin account",
        "body_text": (
            "A platform administrator {{ change }} the SACCO admin account "
            "{{ admin_email }}. If you did not expect this, contact the platform."
        ),
        "variables": {
            "change": "what was done, e.g. added",
            "admin_email": "email of the admin account",
        },
    },
]


def upgrade() -> None:
    op.create_table(
        "support_access_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id", UUID(as_uuid=True), sa.ForeignKey("platform.tenants.id"), nullable=False
        ),
        sa.Column(
            "platform_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("platform.platform_users.id"),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("requested_at", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("expires_at", TIMESTAMP(timezone=True), nullable=False),
        sa.Column("decided_at", TIMESTAMP(timezone=True), nullable=True),
        # A tenant_users id in the SACCO's own schema, so no foreign key.
        sa.Column("decided_by_tenant_user_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "impersonation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("platform.support_impersonations.id"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled','expired')",
            name="ck_support_access_requests_status",
        ),
        schema="platform",
    )
    op.create_index(
        "uq_support_access_requests_open",
        "support_access_requests",
        ["tenant_id", "platform_user_id"],
        unique=True,
        schema="platform",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.execute(
        "UPDATE platform.approval_requests SET status = 'cancelled' "
        "WHERE operation_type = 'platform.start_impersonation' AND status = 'pending'"
    )
    insert = sa.text(
        "INSERT INTO platform.notification_templates "
        "(id, code, channel, locale, subject_template, body_text, variables) "
        "VALUES (:id, :code, :channel, 'en', :subject_template, :body_text, "
        "CAST(:variables AS jsonb)) ON CONFLICT DO NOTHING"
    )
    for row in _TEMPLATES:
        for channel in ("email", "in_app"):
            op.get_bind().execute(
                insert,
                {
                    **row,
                    "id": uuid.uuid4(),
                    "channel": channel,
                    "variables": json.dumps(row["variables"]),
                },
            )


def downgrade() -> None:
    op.execute(
        "DELETE FROM platform.notification_templates "
        "WHERE code IN ('support_access_requested', 'platform_admin_change')"
    )
    op.drop_table("support_access_requests", schema="platform")
