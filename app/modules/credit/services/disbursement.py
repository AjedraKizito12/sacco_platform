# app/modules/credit/services/disbursement.py
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select, text

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

from app.core.idempotency import ensure_same_request
from app.modules.credit.models import Loan, LoanApplication, LoanInstallment
from app.modules.credit.services._schedule import compute_schedule
from app.modules.ledger.models import ChartOfAccount

_log = structlog.get_logger(__name__)

_ACCOUNT_IS_FIXED = (
    "Application already has a disbursement account; it was approved "
    "with the application and cannot be changed at disbursement"
)


class LoanDisbursementService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def disburse(
        self,
        *,
        loan_application_id: uuid.UUID,
        actor_id: uuid.UUID,
        idempotency_key: str,
        disbursement_account_id: uuid.UUID | None = None,
    ) -> Loan:
        """Disburse an approved loan application. All steps in one transaction.

        ``disbursement_account_id`` lets the disbursing operator name the payout
        account when the application has none (member-submitted applications
        never do). It cannot replace an account the application already carries —
        that one was approved through maker-checker.
        """
        from app.modules.ledger.service import LedgerService

        # Step 1: Idempotency guard (checked first so retries don't hit status guard).
        existing_loan = await self._session.scalar(
            select(Loan).where(Loan.idempotency_key == idempotency_key)
        )
        if existing_loan is not None:
            _log.info(
                "credit.disburse.idempotent_hit", idempotency_key=idempotency_key
            )
            return existing_loan

        # Step 2: Lock application row.
        result = await self._session.execute(
            select(LoanApplication)
            .where(LoanApplication.id == loan_application_id)
            .with_for_update()
        )
        application = result.scalar_one_or_none()
        if application is None:
            raise ValueError(f"LoanApplication '{loan_application_id}' not found")
        if application.status != "approved":
            raise ValueError(
                f"Cannot disburse application with status '{application.status}' — "
                f"must be 'approved'"
            )

        # Operator-supplied payout account (only fills a gap, never overrides).
        if disbursement_account_id is not None:
            if application.disbursement_account_id not in (None, disbursement_account_id):
                raise ValueError(_ACCOUNT_IS_FIXED)
            application.disbursement_account_id = disbursement_account_id

        # Fetch product for terms.
        from app.modules.credit.models import LoanProduct

        product = await self._session.get(LoanProduct, application.loan_product_id)
        if product is None:
            raise ValueError(f"LoanProduct '{application.loan_product_id}' not found")

        if application.approved_amount is None or application.approved_term_periods is None:
            raise ValueError(
                "Application is missing approved_amount or approved_term_periods; "
                "cannot disburse before maker-checker approval has populated these."
            )
        principal = application.approved_amount
        term_periods = application.approved_term_periods

        # Step 2b: The guarantors must accept and cover their shares. Checked before
        # anything is written; their savings stay locked until this transaction ends.
        from app.modules.credit.services.guarantor import GuarantorService  # noqa: PLC0415

        guarantor_svc = GuarantorService(self._session)
        covers = await guarantor_svc.require_ready(application, principal, lock=True)

        # Step 3: Resolve GL account IDs from codes.
        principal_recv = await self._session.scalar(
            select(ChartOfAccount).where(
                ChartOfAccount.code == product.gl_principal_receivable_code
            )
        )
        if principal_recv is None:
            raise ValueError(
                f"GL account '{product.gl_principal_receivable_code}' not found"
            )
        interest_recv = await self._session.scalar(
            select(ChartOfAccount).where(
                ChartOfAccount.code == product.gl_interest_receivable_code
            )
        )
        if interest_recv is None:
            raise ValueError(
                f"GL account '{product.gl_interest_receivable_code}' not found"
            )
        interest_income = await self._session.scalar(
            select(ChartOfAccount).where(
                ChartOfAccount.code == product.gl_interest_income_code
            )
        )
        if interest_income is None:
            raise ValueError(
                f"GL account '{product.gl_interest_income_code}' not found"
            )

        # Resolve loan loss expense account (optional).
        loan_loss_id: uuid.UUID | None = None
        if product.gl_loan_loss_expense_code:
            loan_loss_acct = await self._session.scalar(
                select(ChartOfAccount).where(
                    ChartOfAccount.code == product.gl_loan_loss_expense_code
                )
            )
            if loan_loss_acct:
                loan_loss_id = loan_loss_acct.id

        savings_account_id, disbursement_account_id = await self._payout_account(
            application, application.disbursement_account_id
        )

        # Step 4: Generate loan_reference from sequence.
        seq_val_result = await self._session.execute(
            text("SELECT nextval('loan_number_seq')")
        )
        seq_val = seq_val_result.scalar_one()
        disbursement_date = datetime.now(UTC)
        loan_reference = f"LN-{disbursement_date.strftime('%Y%m')}-{seq_val:06d}"

        # Step 5: Create loan row (status=disbursing).
        loan = Loan(
            loan_reference=loan_reference,
            loan_application_id=loan_application_id,
            loan_product_id=product.id,
            member_id=application.member_id,
            status="disbursing",
            principal_amount=principal,
            interest_method=product.interest_method,
            annual_interest_rate=product.annual_interest_rate,
            repayment_frequency=product.repayment_frequency,
            term_periods=term_periods,
            repayment_allocation=product.repayment_allocation,
            disbursement_destination=application.disbursement_destination,
            disbursement_account_id=savings_account_id or application.disbursement_account_id,
            gl_principal_receivable_id=principal_recv.id,
            gl_interest_receivable_id=interest_recv.id,
            gl_interest_income_id=interest_income.id,
            gl_disbursement_account_id=disbursement_account_id,
            gl_loan_loss_expense_id=loan_loss_id,
            outstanding_principal=Decimal("0"),
            disbursed_by=actor_id,
            idempotency_key=idempotency_key,
        )
        self._session.add(loan)
        await self._session.flush()

        # Step 6: Compute amortisation schedule.
        schedule = compute_schedule(
            principal=principal,
            annual_interest_rate=product.annual_interest_rate,
            interest_method=product.interest_method,
            repayment_frequency=product.repayment_frequency,
            term_periods=term_periods,
            disbursement_date=disbursement_date.date(),
        )

        # Step 7: Post disbursement GL entry (principal).
        ledger_svc = LedgerService(self._session)
        disbursement_entry = await ledger_svc.post_journal_entry(
            reference=f"LOAN-DISB-{loan.id}",
            description=f"Loan disbursement: {loan_reference}",
            posted_by=actor_id,
            idempotency_key=f"loan-disb-{idempotency_key}",
            lines=[
                {
                    "account_id": principal_recv.id,
                    "debit_amount": principal,
                    "credit_amount": Decimal("0"),
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
                {
                    "account_id": disbursement_account_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": principal,
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
            ],
        )

        # Step 7b: member_savings — the savings statement row for the GL credit.
        if savings_account_id is not None:
            from app.modules.savings.service import SavingsService  # noqa: PLC0415

            await SavingsService(self._session).record_external_credit(
                savings_account_id=savings_account_id,
                amount=principal,
                journal_entry_id=disbursement_entry.id,
                source_module="credit",
                source_id=loan.id,
                narration=f"Loan disbursement: {loan_reference}",
                idempotency_key=f"loan-disb-savings-{idempotency_key}",
            )

        # Step 8: Write installments.
        first_due = schedule[0].due_date
        last_due = schedule[-1].due_date
        for inst in schedule:
            self._session.add(
                LoanInstallment(
                    loan_id=loan.id,
                    period_number=inst.period_number,
                    due_date=inst.due_date,
                    principal_due=inst.principal_due,
                    interest_due=inst.interest_due,
                    total_due=inst.total_due,
                )
            )

        # Step 9: Set snapshot.
        loan.outstanding_principal = principal
        loan.first_repayment_due = first_due
        loan.maturity_date = last_due

        # Step 10: Flat method — post interest booking GL entry at disbursement.
        if product.interest_method == "flat":
            total_interest = sum((i.interest_due for i in schedule), Decimal("0"))
            if total_interest > Decimal("0"):
                await ledger_svc.post_journal_entry(
                    reference=f"LOAN-INT-BOOK-{loan.id}",
                    description=f"Flat interest booking: {loan_reference}",
                    posted_by=actor_id,
                    idempotency_key=f"loan-int-book-{idempotency_key}",
                    lines=[
                        {
                            "account_id": interest_recv.id,
                            "debit_amount": total_interest,
                            "credit_amount": Decimal("0"),
                            "sub_ledger_type": "loan",
                            "sub_ledger_id": loan.id,
                        },
                        {
                            "account_id": interest_income.id,
                            "debit_amount": Decimal("0"),
                            "credit_amount": total_interest,
                            "sub_ledger_type": "loan",
                            "sub_ledger_id": loan.id,
                        },
                    ],
                )
                # Owed from today, as booked. Installments say when each part is due.
                loan.accrued_interest = total_interest

        # Step 11: Finalize.
        loan.status = "disbursed"

        # ── Step 11a: Place guarantor liens (none when required_guarantors=0) ──
        await guarantor_svc.place_liens(loan_id=loan.id, covers=covers)

        loan.disbursed_at = disbursement_date
        application.status = "disbursed"
        await self._session.flush()

        _log.info(
            "credit.loan.disbursed",
            loan_id=str(loan.id),
            loan_reference=loan_reference,
            principal=str(principal),
            destination=application.disbursement_destination,
        )
        return loan

    async def request_payout(
        self,
        *,
        loan_application_id: uuid.UUID,
        requested_by: uuid.UUID,
        idempotency_key: str,
        disbursement_account_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Ask for an approved application to be paid out. Returns the request's id.

        Everything the payout will check is checked now too, so a request that can't
        be paid is refused here and not in front of the approver.
        """
        from app.modules.credit.services.guarantor import GuarantorService  # noqa: PLC0415
        from app.modules.maker_checker.service import ApprovalService  # noqa: PLC0415

        # The lock also makes two people asking at once take turns.
        application = await self._session.scalar(
            select(LoanApplication)
            .where(LoanApplication.id == loan_application_id)
            .with_for_update()
        )
        if application is None:
            raise ValueError(f"LoanApplication '{loan_application_id}' not found")

        account = str(disbursement_account_id) if disbursement_account_id else None
        approvals = ApprovalService(self._session)
        waiting = await approvals.find_pending(
            "credit.disburse_loan", {"application_id": str(loan_application_id)}
        )
        if waiting is not None:
            if waiting.payload["idempotency_key"] == idempotency_key:
                ensure_same_request((waiting.payload["disbursement_account_id"], account))
                return waiting.id
            raise ValueError("A payout of this loan is already waiting for approval")

        if application.status != "approved" or application.approved_amount is None:
            raise ValueError(
                f"Cannot disburse application with status '{application.status}' — "
                f"must be 'approved'"
            )
        if (
            disbursement_account_id is not None
            and application.disbursement_account_id not in (None, disbursement_account_id)
        ):
            raise ValueError(_ACCOUNT_IS_FIXED)
        await GuarantorService(self._session).require_ready(
            application, application.approved_amount
        )
        await self._payout_account(
            application, application.disbursement_account_id or disbursement_account_id
        )

        request = await approvals.submit(
            operation_type="credit.disburse_loan",
            payload={
                "application_id": str(loan_application_id),
                "amount": str(application.approved_amount),
                "disbursement_account_id": account,
                "requested_by": str(requested_by),
                "idempotency_key": idempotency_key,
            },
            requested_by=requested_by,
        )
        return request.id

    async def _payout_account(
        self, application: LoanApplication, account_id: uuid.UUID | None
    ) -> tuple[uuid.UUID | None, uuid.UUID]:
        """Return (savings account, or None; the ledger account to credit).

        - cash / internal_gl: ``account_id`` IS the ledger account.
        - member_savings: ``account_id`` is the member's savings account (or None →
          their only one). The credit goes to that savings product's liability
          account and disburse() writes a savings statement row with it.
        """
        from app.modules.ledger.service import LedgerService  # noqa: PLC0415

        if application.disbursement_destination == "member_savings":
            return await self._resolve_member_savings_account(application, account_id)
        if account_id is None:
            raise ValueError(
                "disbursement_account_id is required for 'cash' and "
                "'internal_gl' destinations"
            )
        gl_account = await LedgerService(self._session).require_usable_account(
            account_id,
            "cash_payment"
            if application.disbursement_destination == "cash"
            else "loan_payout_internal",
        )
        return None, gl_account.id

    async def _resolve_member_savings_account(
        self, application: LoanApplication, account_id: uuid.UUID | None
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Return (savings_account_id, savings liability GL account id).

        Uses ``account_id`` when set (it must belong to the
        borrower); otherwise the borrower's only savings account. Refuses to
        guess when the member has none or several.
        """
        from app.modules.savings.service import SavingsService  # noqa: PLC0415

        savings_svc = SavingsService(self._session)
        if account_id is not None:
            account = await savings_svc.get_account(account_id)
            if account.member_id != application.member_id:
                raise ValueError(
                    f"Savings account '{account.id}' does not belong to the borrower"
                )
        else:
            member_accounts = await savings_svc.list_accounts(member_id=application.member_id)
            if not member_accounts:
                raise ValueError(
                    "Cannot disburse to member savings: the member has no savings account"
                )
            if len(member_accounts) > 1:
                raise ValueError(
                    "Cannot disburse to member savings: the member has more than one "
                    "savings account and the application does not name one"
                )
            account = member_accounts[0]
        return account.id, account.liability_account_id
