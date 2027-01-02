"""Correcting member details: three new permissions for the starting roles.

Given only where the SACCO still has a role of that name that can see members:
the Loan officer corrects contact details and asks for identity changes, the Manager
corrects contact details and approves identity changes.

``_GRANTS`` is frozen here; app/modules/iam/permissions.py holds the living list.

Revision: 031
Depends on: 030
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "031"
down_revision = "030"
branch_labels = None
depends_on = None

_GRANTS = (
    ("Manager", "members.edit"),
    ("Manager", "members.identity_approve"),
    ("Loan officer", "members.edit"),
    ("Loan officer", "members.identity_request"),
)


def upgrade() -> None:
    for role, permission in _GRANTS:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO staff_role_permissions (role_id, permission) "
                "SELECT r.id, :permission FROM staff_roles r "
                "JOIN staff_role_permissions p ON p.role_id = r.id "
                "WHERE r.name = :role AND p.permission = 'members.view' "
                "ON CONFLICT (role_id, permission) DO NOTHING"
            ),
            {"permission": permission, "role": role},
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM staff_role_permissions WHERE permission IN "
        "('members.edit', 'members.identity_request', 'members.identity_approve')"
    )
