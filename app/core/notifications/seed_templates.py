"""Default notification templates (locale 'en') for every catalog default channel.

The platform migration inserts these; tests (which create tables via
Base.metadata, not alembic) call seed_default_templates() directly.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.notifications.catalog import NOTIFICATION_CATALOG
from app.core.notifications.models import NotificationTemplate

_TITLES: dict[str, str] = {
    "password_reset": "Password reset requested",
    "maker_checker_pending": "Approval needed: {{ operation_type }}",
    "maker_checker_approved": "Approved: {{ operation_type }}",
    "maker_checker_rejected": "Rejected: {{ operation_type }}",
    "invoice_issued": "Invoice {{ invoice_number }} issued",
    "invoice_overdue": "Invoice {{ invoice_number }} is overdue",
    "subscription_suspended": "Your subscription is suspended",
    "system_announcement": "{{ title }}",
    "member_activated": "Welcome — your membership is active",
    "kyc_submission_approved": "Your KYC details were approved",
    "kyc_submission_rejected": "Your KYC submission needs changes",
    "loan_application_approved": "Your loan application was approved",
    "loan_application_rejected": "Your loan application was declined",
    "tenant_offboarding_cancelled": "Your SACCO account has been cancelled",
    "tenant_offboarding_read_only": "Your SACCO account is now read-only",
    "tenant_offboarding_archived": "Your SACCO account has been archived",
    "tenant_offboarding_restored": "Your SACCO account has been restored",
    "member_export_ready": "Your export is ready to download",
    "member_export_failed": "Your export could not be generated",
    "loan_repayment_receipt": "Receipt: loan repayment of {{ currency }} {{ amount }}",
    "savings_deposit_receipt": "Receipt: savings deposit of {{ currency }} {{ amount }}",
    "savings_withdrawal_receipt": "Receipt: savings withdrawal of {{ currency }} {{ amount }}",
    "support_access_requested": "Platform support is asking to view your SACCO",
    "platform_admin_change": "The platform {{ change }} a SACCO admin account",
    "staff_set_password": "Choose your SACCO password",
    "member_set_password": "Choose your password for online access",
    "member_email_changed": "Your email address was changed",
}

_RECEIPT_FOOTER = (
    "Date: {{ posted_at }}\n"
    "Receipt: {{ receipt_number }}\n\n"
    "If you don't recognise this transaction, contact your SACCO."
)

_BODIES: dict[str, str] = {
    # reset_url exists only while an email is being sent (send_time.py). It is
    # deliberately absent from _VARIABLES, so publish() rejects it as context.
    "password_reset": (
        "{% if reset_url %}"
        "A password reset was requested for your account. "
        "Open this link to choose a new password:\n\n"
        "{{ reset_url }}\n\n"
        "The link works once and expires in 15 minutes. If you didn't ask for "
        "this, ignore this email and your password stays the same."
        "{% else %}"
        "A password reset was requested for your account. "
        "If this wasn't you, contact support."
        "{% endif %}"
    ),
    "member_email_changed": (
        "The email address on your membership at {{ sacco_name }} was changed, and this "
        "address can no longer be used to sign in. "
        "If you did not ask for this, contact your SACCO straight away."
    ),
    # Same rule: reset_url, sacco_name and new_account exist only at send time.
    "staff_set_password": (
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
    ),
    "member_set_password": (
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
    ),
    "maker_checker_pending": (
        "{{ operation_type }} requested by {{ requested_by_label }} "
        "is waiting for approval."
    ),
    "maker_checker_approved": "Your {{ operation_type }} request was approved.",
    "maker_checker_rejected": "Your {{ operation_type }} request was rejected: {{ reason }}",
    "invoice_issued": (
        "Invoice {{ invoice_number }} for {{ amount }} {{ currency }} was issued. "
        "Due {{ due_date }}."
    ),
    "invoice_overdue": (
        "Invoice {{ invoice_number }} for {{ amount }} {{ currency }} is overdue. "
        "Please arrange payment."
    ),
    "subscription_suspended": (
        "Your SACCO's subscription is suspended. Contact the platform administrator."
    ),
    "system_announcement": "{{ body }}",
    "member_activated": "Hello {{ full_name }}, your membership {{ member_number }} is now active.",
    "kyc_submission_approved": (
        "Your submitted KYC details were reviewed and applied to your member record."
    ),
    "kyc_submission_rejected": (
        "Your KYC submission was rejected: {{ reason }}. Please review and resubmit."
    ),
    "loan_application_approved": "Your loan application for {{ amount }} was approved.",
    "loan_application_rejected": "Your loan application was declined: {{ reason }}",
    "tenant_offboarding_cancelled": (
        "{{ tenant_name }}'s account was cancelled on {{ occurred_at }}. "
        "Access is now restricted. Contact the platform administrator to restore it."
    ),
    "tenant_offboarding_read_only": (
        "{{ tenant_name }}'s account entered read-only mode on {{ occurred_at }}. "
        "You can still view records, but changes are disabled."
    ),
    "tenant_offboarding_archived": (
        "{{ tenant_name }}'s account was archived on {{ occurred_at }}. "
        "Data is retained per policy; contact support to retrieve it."
    ),
    "tenant_offboarding_restored": (
        "{{ tenant_name }}'s account was restored to active on {{ occurred_at }}."
    ),
    "member_export_ready": (
        "Your {{ export_type }} export is ready. Open the portal to download it."
    ),
    "member_export_failed": (
        "We couldn't generate your {{ export_type }} export. "
        "Please try again or contact support."
    ),
    "loan_repayment_receipt": (
        "{{ sacco_name }} received your loan repayment.\n\n"
        "Amount: {{ currency }} {{ amount }}\n"
        "Loan: ending {{ loan_ending }}\n" + _RECEIPT_FOOTER
    ),
    "savings_deposit_receipt": (
        "{{ sacco_name }} received your savings deposit.\n\n"
        "Amount: {{ currency }} {{ amount }}\n"
        "Savings product: {{ product_name }}\n" + _RECEIPT_FOOTER
    ),
    "savings_withdrawal_receipt": (
        "{{ sacco_name }} paid out your savings withdrawal.\n\n"
        "Amount: {{ currency }} {{ amount }}\n"
        "Savings product: {{ product_name }}\n" + _RECEIPT_FOOTER
    ),
    "support_access_requested": (
        "{{ requested_by }} from platform support is asking to view your SACCO's "
        "records. Reason: {{ reason }}\n\n"
        "Nothing is shared unless you approve it on the Support access page. "
        "Access is view-only and lasts {{ minutes }} minutes."
    ),
    "platform_admin_change": (
        "A platform administrator {{ change }} the SACCO admin account "
        "{{ admin_email }}. If you did not expect this, contact the platform."
    ),
}

# Shared allow-list for the four tenant offboarding notices.
_OFFBOARDING_VARS: dict[str, str] = {
    "tenant_name": "SACCO tenant name",
    "to_state": "new lifecycle state",
    "occurred_at": "ISO 8601 timestamp",
}

# Shared allow-list for the two member-export notices. These keys MUST cover
# every context key MemberExportService._notify() publishes (export_type,
# export_id, status_path), because publish() enforces context keys ⊆ the union
# of active templates' variables once templates are seeded.
_EXPORT_VARS: dict[str, str] = {
    "export_type": "export type, e.g. full_record",
    "export_id": "export row id (UUID)",
    "status_path": "portal path to the export",
}

# Shared by the three receipts. No balances, member numbers or full loan
# references: a receipt can be read by anyone who can open the mailbox.
_RECEIPT_VARS: dict[str, str] = {
    "sacco_name": "SACCO name",
    "amount": "formatted amount",
    "currency": "ISO code",
    "posted_at": "e.g. 28 Dec 2026, 10:08 UTC",
    "receipt_number": "short receipt reference",
}
_SAVINGS_RECEIPT_VARS = {**_RECEIPT_VARS, "product_name": "savings product name"}

_VARIABLES: dict[str, dict[str, str]] = {
    "password_reset": {},
    "staff_set_password": {},
    "member_set_password": {},
    "member_email_changed": {"sacco_name": "name of the SACCO"},
    "maker_checker_pending": {
        "operation_type": "operation code",
        "requested_by_label": "maker display name",
    },
    "maker_checker_approved": {"operation_type": "operation code"},
    "maker_checker_rejected": {"operation_type": "operation code", "reason": "rejection reason"},
    "invoice_issued": {
        "invoice_number": "e.g. INV-2026-000001",
        "amount": "formatted amount",
        "currency": "ISO code",
        "due_date": "YYYY-MM-DD",
    },
    "invoice_overdue": {
        "invoice_number": "e.g. INV-2026-000001",
        "amount": "formatted amount",
        "currency": "ISO code",
    },
    "subscription_suspended": {},
    "system_announcement": {"title": "announcement title", "body": "announcement body"},
    "member_activated": {"full_name": "member name", "member_number": "member number"},
    "kyc_submission_approved": {},
    "kyc_submission_rejected": {"reason": "reviewer's reason"},
    "loan_application_approved": {"amount": "approved amount"},
    "loan_application_rejected": {"reason": "rejection reason"},
    "tenant_offboarding_cancelled": _OFFBOARDING_VARS,
    "tenant_offboarding_read_only": _OFFBOARDING_VARS,
    "tenant_offboarding_archived": _OFFBOARDING_VARS,
    "tenant_offboarding_restored": _OFFBOARDING_VARS,
    "member_export_ready": _EXPORT_VARS,
    "member_export_failed": _EXPORT_VARS,
    "loan_repayment_receipt": {**_RECEIPT_VARS, "loan_ending": "last 4 digits of the loan reference"},
    "savings_deposit_receipt": _SAVINGS_RECEIPT_VARS,
    "savings_withdrawal_receipt": _SAVINGS_RECEIPT_VARS,
    "support_access_requested": {
        "requested_by": "platform user's name",
        "reason": "reason given",
        "minutes": "length of access",
    },
    "platform_admin_change": {
        "change": "what was done, e.g. added",
        "admin_email": "email of the admin account",
    },
}


def _build() -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    for spec in NOTIFICATION_CATALOG:
        for channel in spec.default_channels:
            rows.append(
                {
                    "code": spec.code,
                    "channel": channel,
                    "locale": "en",
                    "subject_template": _TITLES[spec.code],
                    "body_html": None,
                    "body_text": _BODIES[spec.code],
                    "sms_body": _BODIES[spec.code] if channel == "sms" else None,
                    "variables": _VARIABLES[spec.code],
                }
            )
    return tuple(rows)


DEFAULT_TEMPLATES: tuple[dict[str, Any], ...] = _build()


async def seed_default_templates(session: AsyncSession) -> int:
    """Insert any missing default templates. Idempotent; returns inserted count."""
    existing = {
        (code, channel, locale)
        for code, channel, locale in (
            await session.execute(
                select(
                    NotificationTemplate.code,
                    NotificationTemplate.channel,
                    NotificationTemplate.locale,
                )
            )
        ).all()
    }
    inserted = 0
    for row in DEFAULT_TEMPLATES:
        if (row["code"], row["channel"], row["locale"]) in existing:
            continue
        session.add(NotificationTemplate(**row))
        inserted += 1
    await session.flush()
    return inserted
