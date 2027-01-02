"""Seed the notice sent to a member's old address when their email is changed.

Rows frozen here; on a fresh database migration 011 has already seeded them.

Revision: 023
Depends on: 022
"""
from __future__ import annotations

import uuid

import sqlalchemy as sa

from alembic import op

revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None

_BODY = (
    "The email address on your membership at {{ sacco_name }} was changed, and this "
    "address can no longer be used to sign in. "
    "If you did not ask for this, contact your SACCO straight away."
)


def upgrade() -> None:
    insert = sa.text(
        "INSERT INTO platform.notification_templates "
        "(id, code, channel, locale, subject_template, body_text, variables) "
        "VALUES (:id, 'member_email_changed', :channel, 'en', 'Your email address was changed', "
        ":body, jsonb_build_object('sacco_name', 'name of the SACCO')) ON CONFLICT DO NOTHING"
    )
    for channel in ("email", "in_app"):
        op.get_bind().execute(insert, {"id": uuid.uuid4(), "channel": channel, "body": _BODY})


def downgrade() -> None:
    op.execute("DELETE FROM platform.notification_templates WHERE code = 'member_email_changed'")
