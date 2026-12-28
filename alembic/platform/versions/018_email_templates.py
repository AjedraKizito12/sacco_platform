"""Seed the three member receipt templates; add the link to the reset email.

The reset template is only changed where it still has the original text, so an
operator's own wording is kept (it then needs {{ reset_url }} added by hand).

Rows are frozen here (not imported) so later edits to seed_templates.py can't
rewrite this migration. ON CONFLICT DO NOTHING: on a fresh database, migration
011 has already seeded them from the live DEFAULT_TEMPLATES.

Revision: 018
Depends on: 017
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa

from alembic import op

revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None

_CODES = ("loan_repayment_receipt", "savings_deposit_receipt", "savings_withdrawal_receipt")

_ROWS: list[dict[str, Any]] = [{'code': 'loan_repayment_receipt',
  'channel': 'email',
  'subject_template': 'Receipt: loan repayment of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} received your loan repayment.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Loan: ending {{ loan_ending }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'loan_ending': 'last 4 digits of the loan reference'}},
 {'code': 'loan_repayment_receipt',
  'channel': 'in_app',
  'subject_template': 'Receipt: loan repayment of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} received your loan repayment.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Loan: ending {{ loan_ending }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'loan_ending': 'last 4 digits of the loan reference'}},
 {'code': 'savings_deposit_receipt',
  'channel': 'email',
  'subject_template': 'Receipt: savings deposit of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} received your savings deposit.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Savings product: {{ product_name }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'product_name': 'savings product name'}},
 {'code': 'savings_deposit_receipt',
  'channel': 'in_app',
  'subject_template': 'Receipt: savings deposit of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} received your savings deposit.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Savings product: {{ product_name }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'product_name': 'savings product name'}},
 {'code': 'savings_withdrawal_receipt',
  'channel': 'email',
  'subject_template': 'Receipt: savings withdrawal of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} paid out your savings withdrawal.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Savings product: {{ product_name }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'product_name': 'savings product name'}},
 {'code': 'savings_withdrawal_receipt',
  'channel': 'in_app',
  'subject_template': 'Receipt: savings withdrawal of {{ currency }} {{ amount }}',
  'body_text': '{{ sacco_name }} paid out your savings withdrawal.\n'
               '\n'
               'Amount: {{ currency }} {{ amount }}\n'
               'Savings product: {{ product_name }}\n'
               'Date: {{ posted_at }}\n'
               'Receipt: {{ receipt_number }}\n'
               '\n'
               "If you don't recognise this transaction, contact your SACCO.",
  'variables': {'sacco_name': 'SACCO name',
                'amount': 'formatted amount',
                'currency': 'ISO code',
                'posted_at': 'e.g. 28 Dec 2026, 10:08 UTC',
                'receipt_number': 'short receipt reference',
                'product_name': 'savings product name'}}]

_OLD_RESET_BODY = "A password reset was requested for your account. If this wasn't you, contact support."
_NEW_RESET_BODY = (
    '{% if reset_url %}A password reset was requested for your account. Open this link to '
    'choose a new password:\n\n{{ reset_url }}\n\nThe link works once and expires in 15 minutes. If '
    "you didn't ask for this, ignore this email and your password stays the same.{% else %}A "
    "password reset was requested for your account. If this wasn't you, contact support.{% "
    'endif %}'
)


def _swap_reset_body(old: str, new: str) -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE platform.notification_templates SET body_text = :new, updated_at = now() "
            "WHERE code = 'password_reset' AND body_text = :old"
        ),
        {"old": old, "new": new},
    )


def upgrade() -> None:
    insert = sa.text(
        "INSERT INTO platform.notification_templates "
        "(id, code, channel, locale, subject_template, body_text, variables) "
        "VALUES (:id, :code, :channel, 'en', :subject_template, :body_text, "
        "CAST(:variables AS jsonb)) ON CONFLICT DO NOTHING"
    )
    for row in _ROWS:
        op.get_bind().execute(
            insert, {**row, "id": uuid.uuid4(), "variables": json.dumps(row["variables"])}
        )
    _swap_reset_body(_OLD_RESET_BODY, _NEW_RESET_BODY)


def downgrade() -> None:
    _swap_reset_body(_NEW_RESET_BODY, _OLD_RESET_BODY)
    op.get_bind().execute(
        sa.text(
            "DELETE FROM platform.notification_templates WHERE code IN :codes"
        ).bindparams(sa.bindparam("codes", expanding=True)),
        {"codes": list(_CODES)},
    )
