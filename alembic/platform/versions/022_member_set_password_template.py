"""Seed the email that carries a member's own set-password link.

Rows frozen here; on a fresh database migration 011 has already seeded them.

Revision: 022
Depends on: 021
"""
from __future__ import annotations

import uuid

import sqlalchemy as sa

from alembic import op

revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None

_BODY = (
    "{% if reset_url %}"
    "{% if new_account %}"
    "{{ sacco_name }} has set up online access to your membership. "
    "{% else %}"
    "{{ sacco_name }} has sent you a link to choose a new password for your online access. "
    "{% endif %}"
    "Open this link to choose your password:\n\n"
    "{{ reset_url }}\n\n"
    "It works once and expires in 24 hours. After that, use Forgot password on the "
    "sign-in page to get a new one. If you didn't expect this, contact your SACCO."
    "{% else %}"
    "A link to choose your password was sent to your email address."
    "{% endif %}"
)


def upgrade() -> None:
    insert = sa.text(
        "INSERT INTO platform.notification_templates "
        "(id, code, channel, locale, subject_template, body_text, variables) "
        "VALUES (:id, 'member_set_password', :channel, 'en', 'Choose your password for online access', "
        ":body, CAST('{}' AS jsonb)) ON CONFLICT DO NOTHING"
    )
    for channel in ("email", "in_app"):
        op.get_bind().execute(insert, {"id": uuid.uuid4(), "channel": channel, "body": _BODY})


def downgrade() -> None:
    op.execute("DELETE FROM platform.notification_templates WHERE code = 'member_set_password'")
