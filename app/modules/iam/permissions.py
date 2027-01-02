"""What SACCO staff can be allowed to do: the fixed permission catalogue.

Pure: no database, no I/O. Roles are made of these keys; routes name them through
``needs(...)`` in ``app.modules.iam.dependencies``. Adding a permission means a row
here and, if existing roles should have it, a tenant migration.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Kind = Literal["view", "work", "approve", "manage"]


@dataclass(frozen=True)
class Permission:
    key: str
    kind: Kind
    label: str
    # Added automatically when a role gets this permission.
    needs: tuple[str, ...] = ()
    # Held by the SACCO admin only; can't be put into a role.
    admin_only: bool = False

    @property
    def area(self) -> str:
        return self.key.split(".", 1)[0]


AREAS: dict[str, str] = {
    "members": "Members",
    "savings": "Savings",
    "shares": "Shares",
    "loans": "Loans",
    "fees": "Fees",
    "reversals": "Reversals",
    "ledger": "Ledger",
    "reports": "Reports",
    "audit": "Audit log",
    "staff": "Staff",
    "settings": "Settings",
}

_SAVINGS = ("savings.view", "members.view")
_SHARES = ("shares.view", "members.view")
_LOANS = ("loans.view", "members.view")
_FEES = ("fees.view", "members.view")
_EVERY_PAYMENT = ("savings.view", "shares.view", "loans.view", "fees.view", "members.view")

CATALOGUE: tuple[Permission, ...] = (
    Permission("members.view", "view", "See members and their KYC"),
    Permission("members.register", "work", "Register members", ("members.view",)),
    Permission("members.edit", "work", "Correct members' contact details", ("members.view",)),
    Permission(
        "members.identity_request", "work",
        "Ask to correct a member's name, birth date, ID or email", ("members.view",),
    ),
    Permission(
        "members.identity_approve", "approve",
        "Approve changes to a member's name, birth date, ID or email", ("members.view",),
    ),
    Permission("members.review_kyc", "work", "Review KYC submissions", ("members.view",)),
    Permission("members.portal_access", "work", "Set up members' portal access", ("members.view",)),
    Permission("members.status_request", "work", "Request member status changes", ("members.view",)),
    Permission(
        "members.status_approve", "approve", "Approve member status changes", ("members.view",)
    ),
    Permission("savings.view", "view", "See savings products and accounts"),
    Permission("savings.open_account", "work", "Open savings accounts", _SAVINGS),
    Permission("savings.deposit", "work", "Take deposits", _SAVINGS),
    Permission("savings.withdraw_request", "work", "Request withdrawals", _SAVINGS),
    Permission("savings.withdraw_approve", "approve", "Approve withdrawals", _SAVINGS),
    Permission("savings.manage_products", "manage", "Manage savings products", ("savings.view",)),
    Permission("shares.view", "view", "See share products and accounts"),
    Permission("shares.open_account", "work", "Open share accounts", _SHARES),
    Permission("shares.purchase", "work", "Take share payments", _SHARES),
    Permission("shares.redeem_request", "work", "Request share redemptions", _SHARES),
    Permission("shares.redeem_approve", "approve", "Approve share redemptions", _SHARES),
    Permission("shares.manage_products", "manage", "Manage share products", ("shares.view",)),
    Permission("loans.view", "view", "See loan products, applications and loans"),
    Permission("loans.prepare", "work", "Prepare loan applications and guarantors", _LOANS),
    Permission("loans.approve", "approve", "Approve loan applications", _LOANS),
    Permission("loans.payout_request", "work", "Request loan payouts", (*_LOANS, "savings.view")),
    Permission("loans.payout_approve", "approve", "Approve loan payouts", _LOANS),
    Permission("loans.repay", "work", "Take loan repayments and recoveries", _LOANS),
    Permission("loans.payroll_request", "work", "Submit payroll repayment batches", _LOANS),
    Permission("loans.payroll_approve", "approve", "Approve payroll repayment batches", _LOANS),
    Permission("loans.write_off_request", "work", "Request write-offs", _LOANS),
    Permission("loans.write_off_approve", "approve", "Approve write-offs", _LOANS),
    Permission("loans.restructure_request", "work", "Request changed loan terms", _LOANS),
    Permission("loans.restructure_approve", "approve", "Approve changed loan terms", _LOANS),
    Permission("loans.manage_products", "manage", "Manage loan products",
               ("loans.view", "fees.view")),
    Permission("fees.view", "view", "See fee types and charges"),
    Permission("fees.charge", "work", "Charge fees", _FEES),
    Permission("fees.collect", "work", "Take fee payments", _FEES),
    Permission("fees.waive_request", "work", "Ask to waive a fee or penalty", _FEES),
    Permission("fees.waive_approve", "approve", "Approve fee waivers", _FEES),
    Permission("fees.manage_types", "manage", "Manage fee types and scheduled fees", ("fees.view",)),
    Permission("reversals.request", "work", "Ask to reverse a payment", _EVERY_PAYMENT),
    Permission("reversals.approve", "approve", "Approve reversals", _EVERY_PAYMENT),
    Permission("ledger.view", "view", "See ledger accounts and entries"),
    Permission("ledger.journal_request", "work", "Request manual ledger entries", ("ledger.view",)),
    Permission(
        "ledger.journal_approve", "approve", "Approve manual ledger entries", ("ledger.view",)
    ),
    Permission("ledger.manage_accounts", "manage", "Manage ledger accounts", ("ledger.view",)),
    Permission("reports.dashboard", "view", "See the totals on the home page"),
    Permission("reports.loans", "view", "See the loan portfolio report"),
    Permission("reports.savings", "view", "See the savings and fee reports"),
    Permission("reports.financial", "view", "See the trial balance and income statement"),
    Permission("reports.export_member", "work", "Export a member's full record", ("members.view",)),
    Permission("audit.own_area", "view", "See the audit log for their own work areas"),
    Permission("audit.view", "view", "See the whole audit log"),
    Permission("staff.manage", "manage", "Add and manage staff"),
    Permission("staff.manage_roles", "manage", "Create roles and give them to staff", ("staff.manage",)),
    Permission("settings.view", "view", "See the SACCO's organization details"),
    Permission("settings.billing", "view", "See the SACCO's subscription and invoices"),
    Permission(
        "settings.organization", "manage", "Manage organization details and KYC rules",
        ("settings.view",),
    ),
    Permission(
        "settings.support_access", "manage", "Allow platform support to look in", admin_only=True
    ),
    Permission(
        "settings.raise_request", "manage", "Raise approval requests by hand", admin_only=True
    ),
    Permission(
        "settings.approval_rules", "manage", "Set the amount that needs two approvers",
        admin_only=True,
    ),
)

BY_KEY: dict[str, Permission] = {p.key: p for p in CATALOGUE}
ALL: frozenset[str] = frozenset(BY_KEY)
ADMIN_ONLY: frozenset[str] = frozenset(p.key for p in CATALOGUE if p.admin_only)
APPROVALS: frozenset[str] = frozenset(p.key for p in CATALOGUE if p.kind == "approve")

# The Admin role (``tenant_users.is_admin``): everything except daily entry.
ADMIN_PERMISSIONS: frozenset[str] = frozenset(
    p.key for p in CATALOGUE if p.kind != "work"
) | {"reports.export_member"}


@dataclass(frozen=True)
class StartingRole:
    name: str
    description: str
    permissions: frozenset[str]


# Every SACCO starts with these and may change them. Tenant migrations 027
# to 031 hold a frozen copy; a test keeps the two equal.
STARTING_ROLES: tuple[StartingRole, ...] = (
    StartingRole(
        "Manager",
        "Registers members, approves requests and sees all reports.",
        frozenset({
            "members.view", "members.register", "members.review_kyc", "members.portal_access",
            "members.status_approve", "members.edit", "members.identity_approve",
            "savings.view", "savings.open_account", "savings.withdraw_approve",
            "shares.view", "shares.open_account", "shares.redeem_approve",
            "loans.view", "loans.approve", "loans.payout_approve", "loans.payroll_approve",
            "loans.write_off_approve", "loans.restructure_approve",
            "fees.view", "fees.waive_approve",
            "reversals.approve",
            "ledger.view", "ledger.journal_request",
            "reports.dashboard", "reports.loans", "reports.savings", "reports.financial",
            "reports.export_member",
            "audit.view",
            "settings.view", "settings.billing",
        }),
    ),
    StartingRole(
        "Loan officer",
        "Registers members, reviews KYC and prepares loans.",
        frozenset({
            "members.view", "members.register", "members.review_kyc", "members.portal_access",
            "members.status_request", "members.edit", "members.identity_request",
            "savings.view", "savings.open_account",
            "shares.view", "shares.open_account",
            "loans.view", "loans.prepare", "loans.write_off_request", "loans.restructure_request",
            "fees.view",
            "reports.dashboard", "reports.loans",
            "audit.own_area",
        }),
    ),
    StartingRole(
        "Cashier",
        "Takes money in and requests withdrawals and loan payouts.",
        frozenset({
            "members.view",
            "savings.view", "savings.deposit", "savings.withdraw_request",
            "shares.view", "shares.purchase", "shares.redeem_request",
            "loans.view", "loans.repay", "loans.payout_request", "loans.payroll_request",
            "fees.view", "fees.charge", "fees.collect", "fees.waive_request",
            "reversals.request",
            "reports.dashboard", "reports.savings",
            "audit.own_area",
        }),
    ),
)

# Forms that move money or set up products offer a ledger account to choose, so
# these may read the account list (names and uses, no balances).
ACCOUNT_LIST: tuple[str, ...] = (
    "ledger.view", "savings.deposit", "savings.withdraw_request", "savings.manage_products",
    "shares.purchase", "shares.redeem_request", "shares.manage_products",
    "loans.prepare", "loans.payout_request", "loans.repay", "loans.payroll_request",
    "loans.write_off_request", "loans.manage_products",
    "fees.charge", "fees.collect", "fees.manage_types",
)

# Which part of the audit log belongs to which area, for ``audit.own_area``.
AUDIT_AREAS: dict[str, frozenset[str]] = {
    "members": frozenset({"members", "kyc_submissions"}),
    "savings": frozenset({"savings_accounts", "savings_transactions", "savings_products"}),
    "shares": frozenset({"member_share_accounts", "share_transactions", "share_products"}),
    "loans": frozenset({
        "loan_applications", "loans", "loan_products", "loan_guarantors", "loan_repayments",
        "loan_restructurings", "payroll_batches",
    }),
    "fees": frozenset({"fee_types", "fee_assessments", "fee_collections"}),
}


def with_needed(keys: set[str] | frozenset[str]) -> frozenset[str]:
    """``keys`` plus everything they need to be usable."""
    out = set(keys)
    waiting = list(keys)
    while waiting:
        for needed in BY_KEY[waiting.pop()].needs:
            if needed not in out:
                out.add(needed)
                waiting.append(needed)
    return frozenset(out)


def own_audit_tables(held: frozenset[str]) -> frozenset[str]:
    """Audit tables of the areas where someone does more than look."""
    areas = {BY_KEY[key].area for key in held if BY_KEY[key].kind != "view"}
    return frozenset().union(*(tables for area, tables in AUDIT_AREAS.items() if area in areas))


class PermissionDenied(Exception):
    """The signed-in person may not do this. Answered as a 403 (app.main)."""

    code = "permission_denied"

    def __init__(self, message: str) -> None:
        super().__init__(message)

    @classmethod
    def missing(cls, *keys: str) -> PermissionDenied:
        # Several keys mean "any of these"; the first is the usual one.
        return cls(
            f"Your roles don't allow this: {BY_KEY[keys[0]].label}. "
            "Ask your SACCO admin if you need it."
        )
