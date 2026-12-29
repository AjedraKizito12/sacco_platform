"""Scheduled fees wait for a confirmed start date.

The daily job used to charge every active member as soon as a scheduled fee
existed. ``fee_types.charging_starts_on`` is the date a SACCO admin confirmed;
NULL means nobody has, and the job skips the fee.

A fee the job has already charged keeps running, dated from its first charge.
Every other scheduled fee waits, including the annual fee that migration 024
repaired and that would otherwise charge everyone on the next run.

Revision: 026
Depends on: 025
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "026"
down_revision = "025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("fee_types", sa.Column("charging_starts_on", sa.Date(), nullable=True))
    # Only the daily job posts with a "sched-" key; charges typed in by staff
    # use "manual-" and do not mean the schedule was ever running.
    op.execute(
        "UPDATE fee_types ft SET charging_starts_on = first.charged_on "
        "FROM (SELECT fa.fee_type_id, MIN(fa.assessed_at)::date AS charged_on "
        "      FROM fee_assessments fa JOIN journal_entries je ON je.id = fa.journal_entry_id "
        "      WHERE je.idempotency_key LIKE 'fee-assess-sched-%' "
        "      GROUP BY fa.fee_type_id) first "
        "WHERE first.fee_type_id = ft.id AND ft.trigger_kind = 'schedule' AND ft.is_active"
    )


def downgrade() -> None:
    op.drop_column("fee_types", "charging_starts_on")
