"""Staff roles: each SACCO defines its own, a person may hold several.

Creates the role tables and the approval settings, and gives every SACCO the three
starting roles. A new SACCO gets them here too: it is migrated before it has staff.

Existing staff get all three, so nobody loses access. The Admin role is
``tenant_users.is_admin`` and needs no row. One thing account managers can do today
is in none of the three: approving manual ledger entries, which the agreed duties
leave to the admin. A SACCO that already has account managers therefore also gets a
"Journal approver" role, held by them, which its admin can take away.

``_ROLES`` is frozen here; app/modules/iam/permissions.py holds the living list.

Revision: 027
Depends on: 026
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None

_ROLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "Manager",
        "Registers members, approves requests and sees all reports.",
        (
            "audit.view",
            "fees.view",
            "ledger.journal_request",
            "ledger.view",
            "loans.approve",
            "loans.payout_approve",
            "loans.payroll_approve",
            "loans.restructure_approve",
            "loans.view",
            "loans.write_off_approve",
            "members.portal_access",
            "members.register",
            "members.review_kyc",
            "members.status_approve",
            "members.view",
            "reports.dashboard",
            "reports.export_member",
            "reports.financial",
            "reports.loans",
            "reports.savings",
            "savings.open_account",
            "savings.view",
            "savings.withdraw_approve",
            "settings.billing",
            "settings.view",
            "shares.open_account",
            "shares.redeem_approve",
            "shares.view",
        ),
    ),
    (
        "Loan officer",
        "Registers members, reviews KYC and prepares loans.",
        (
            "audit.own_area",
            "fees.view",
            "loans.prepare",
            "loans.restructure_request",
            "loans.view",
            "loans.write_off_request",
            "members.portal_access",
            "members.register",
            "members.review_kyc",
            "members.status_request",
            "members.view",
            "reports.dashboard",
            "reports.loans",
            "savings.open_account",
            "savings.view",
            "shares.open_account",
            "shares.view",
        ),
    ),
    (
        "Cashier",
        "Takes money in and requests withdrawals and loan payouts.",
        (
            "audit.own_area",
            "fees.charge",
            "fees.collect",
            "fees.view",
            "loans.payout_request",
            "loans.payroll_request",
            "loans.repay",
            "loans.view",
            "members.view",
            "reports.dashboard",
            "reports.savings",
            "savings.deposit",
            "savings.view",
            "savings.withdraw_request",
            "shares.purchase",
            "shares.redeem_request",
            "shares.view",
        ),
    ),
)

_JOURNAL_APPROVER = (
    "Journal approver",
    "Approves manual ledger entries, as account managers could before roles.",
    ("ledger.journal_approve", "ledger.view"),
)

# Real staff, not the accounts platform support looks in with.
_ACCOUNT_MANAGERS = "impersonation_id IS NULL AND NOT is_admin"


def _uuid_pk() -> sa.Column[object]:
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    )


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _add_role(name: str, description: str, permissions: tuple[str, ...], holders: str) -> None:
    bind = op.get_bind()
    role_id = bind.scalar(
        sa.text("INSERT INTO staff_roles (name, description) VALUES (:n, :d) RETURNING id"),
        {"n": name, "d": description},
    )
    for permission in permissions:
        bind.execute(
            sa.text("INSERT INTO staff_role_permissions (role_id, permission) VALUES (:r, :p)"),
            {"r": role_id, "p": permission},
        )
    bind.execute(
        sa.text(
            "INSERT INTO staff_user_roles (user_id, role_id) "
            f"SELECT id, :r FROM tenant_users WHERE {holders}"  # noqa: S608 — constants above
        ),
        {"r": role_id},
    )


def upgrade() -> None:
    op.create_table(
        "staff_roles",
        _uuid_pk(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        _now("created_at"),
        _now("updated_at"),
    )
    op.create_index("uq_staff_roles_name", "staff_roles", [sa.text("lower(name)")], unique=True)
    op.create_table(
        "staff_role_permissions",
        _uuid_pk(),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("staff_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("permission", sa.Text(), nullable=False),
        sa.UniqueConstraint("role_id", "permission", name="uq_staff_role_permissions"),
    )
    op.create_table(
        "staff_user_roles",
        _uuid_pk(),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenant_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("staff_roles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        _now("created_at"),
        sa.UniqueConstraint("user_id", "role_id", name="uq_staff_user_roles"),
    )
    op.create_index("ix_staff_user_roles_role_id", "staff_user_roles", ["role_id"])
    op.create_table(
        "approval_settings",
        _uuid_pk(),
        sa.Column("singleton", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("two_approver_amount", sa.Numeric(19, 4), nullable=True),
        _now("updated_at"),
        sa.UniqueConstraint("singleton", name="uq_approval_settings_singleton"),
        sa.CheckConstraint("singleton", name="ck_approval_settings_singleton"),
        sa.CheckConstraint("two_approver_amount >= 0", name="ck_approval_settings_amount"),
    )

    for name, description, permissions in _ROLES:
        _add_role(name, description, permissions, "impersonation_id IS NULL")
    if op.get_bind().scalar(
        sa.text(f"SELECT EXISTS (SELECT 1 FROM tenant_users WHERE {_ACCOUNT_MANAGERS})")  # noqa: S608
    ):
        _add_role(*_JOURNAL_APPROVER, _ACCOUNT_MANAGERS)


def downgrade() -> None:
    """Back to admin / account manager, which ``is_admin`` still records."""
    op.drop_table("approval_settings")
    op.drop_table("staff_user_roles")
    op.drop_table("staff_role_permissions")
    op.drop_table("staff_roles")
