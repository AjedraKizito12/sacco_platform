"""Seed the email that carries a staff member's own set-password link.

Rows frozen here; on a fresh database migration 011 has already seeded them.

Revision: 021
Depends on: 020
"""
from __future__ import annotations

import uuid

import sqlalchemy as sa

from alembic import op

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None

_BODY = (
    "{% if reset_url %}"
    "{% if new_account %}"
    "A staff account was created for you at {{ sacco_name }}. "
    "{% else %}"
    "An administrator asked for your {{ sacco_name }} password to be reset. "
    "{% endif %}"
    "Open this link to choose your password:\n\n"
    "{{ reset_url }}\n\n"
    "The link was sent only to you. It works once and expires in 24 hours. "
    "After that, use Forgot password on the sign-in page to get a new one."
    "{% else %}"
    "A link to choose your password was sent to your email address."
    "{% endif %}"
)


def upgrade() -> None:
    insert = sa.text(
        "INSERT INTO platform.notification_templates "
        "(id, code, channel, locale, subject_template, body_text, variables) "
        "VALUES (:id, 'staff_set_password', :channel, 'en', 'Choose your SACCO password', "
        ":body, CAST('{}' AS jsonb)) ON CONFLICT DO NOTHING"
    )
    for channel in ("email", "in_app"):
        op.get_bind().execute(insert, {"id": uuid.uuid4(), "channel": channel, "body": _BODY})


def downgrade() -> None:
    op.execute("DELETE FROM platform.notification_templates WHERE code = 'staff_set_password'")
