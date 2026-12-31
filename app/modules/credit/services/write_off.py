# app/modules/credit/services/write_off.py
"""LoanWriteOffService — direct and maker-checker write-off paths."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

from app.core.idempotency import ensure_same_request
from app.core.outbox.publisher import EventPublisher
from app.modules.credit.models import Loan, LoanProduct
from app.modules.iam.roles import access
from app.modules.ledger.models import ChartOfAccount, JournalEntry
from app.modules.ledger.service import LedgerService
from app.modules.maker_checker.service import ApprovalService

_log = structlog.get_logger(__name__)

_SYSTEM_ACTOR = uuid.UUID("00000000-0000-0000-0000-000000000000")


class LoanWriteOffService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def write_off(
        self,
        *,
        loan_id: uuid.UUID,
        amount: Decimal,
        reason: str,
        actor_id: uuid.UUID,
        idempotency_key: str,
        loan_loss_account_code: str | None = None,
    ) -> dict[str, Any]:
        """Write off a portion (or all) of a loan's outstanding principal.

        Above the product's write_off_threshold: an approval request (quorum=2).
        At or below it: done now if ``actor_id`` may approve write-offs and the
        amount doesn't need two approvers; otherwise a request (ApprovalService
        works out how many must approve).

        Returns dict with keys:
            direct: bool
            approval_request_id: uuid.UUID | None
            journal_entry_id: uuid.UUID | None
        """
        idem_key = f"loan-wo-{idempotency_key}"

        # Idempotency guard: check if this write-off journal entry already exists.
        existing_entry = await self._session.scalar(
            select(JournalEntry).where(JournalEntry.idempotency_key == idem_key)
        )
        if existing_entry is not None:
            debit = await LedgerService(self._session).get_debit_line(existing_entry.id)
            ensure_same_request((debit.sub_ledger_id, loan_id), (debit.debit_amount, amount))
            _log.info("credit.write_off.idempotent_hit", idempotency_key=idempotency_key)
            return {
                "direct": True,
                "approval_request_id": None,
                "journal_entry_id": existing_entry.id,
            }

        # Lock the loan row.
        loan = await self._session.scalar(
            select(Loan).where(Loan.id == loan_id).with_for_update()
        )
        if loan is None:
            raise ValueError(f"Loan '{loan_id}' not found")

        if loan.status == "written_off":
            raise ValueError(
                f"Loan '{loan_id}' is already written_off — cannot write off again"
            )

        if amount > loan.outstanding_principal:
            raise ValueError(
                f"Write-off amount {amount} exceeds outstanding_principal "
                f"{loan.outstanding_principal} for loan '{loan_id}'"
            )

        loan_loss_account_code = await self._resolve_loan_loss_code(
            loan, loan_loss_account_code
        )

        # Load product for threshold.
        product = await self._session.get(LoanProduct, loan.loan_product_id)
        if product is None:
            raise ValueError(f"LoanProduct '{loan.loan_product_id}' not found")

        approval_svc = ApprovalService(self._session)
        above_threshold = amount > product.write_off_threshold
        if (
            above_threshold
            or await approval_svc.needs_two_approvers(amount)
            or "loans.write_off_approve" not in await access.permissions_of_id(self._session, actor_id)
        ):
            # Maker-checker path.
            request = await approval_svc.submit(
                operation_type="credit.write_off",
                payload={
                    "loan_id": str(loan_id),
                    "amount": str(amount),
                    "reason": reason,
                    "idempotency_key": idempotency_key,
                    "loan_loss_account_code": loan_loss_account_code,
                },
                requested_by=actor_id,
                required_approvals=2 if above_threshold else 1,
            )
            _log.info(
                "credit.write_off.pending_approval",
                loan_id=str(loan_id),
                amount=str(amount),
                approval_request_id=str(request.id),
            )
            return {
                "direct": False,
                "approval_request_id": request.id,
                "journal_entry_id": None,
            }

        # Direct path.
        entry = await self._execute_write_off(
            loan=loan,
            amount=amount,
            reason=reason,
            actor_id=actor_id,
            idem_key=idem_key,
            loan_loss_account_code=loan_loss_account_code,
        )
        return {
            "direct": True,
            "approval_request_id": None,
            "journal_entry_id": entry.id,
        }

    async def _resolve_loan_loss_code(self, loan: Loan, requested: str | None) -> str:
        """The account asked for, else the loan's own, else the only one there is."""
        ledger_svc = LedgerService(self._session)
        if requested is not None:
            return (await ledger_svc.require_usable_code(requested, "loan_loss_expense")).code
        if loan.gl_loan_loss_expense_id is not None:
            return (await ledger_svc.get_account(loan.gl_loan_loss_expense_id)).code
        only = await ledger_svc.find_only_account_for("loan_loss_expense")
        if only is None:
            raise ValueError("Choose the loan-loss ledger account for this write-off")
        return only.code

    async def _execute_write_off(
        self,
        *,
        loan: Loan,
        amount: Decimal,
        reason: str,
        actor_id: uuid.UUID,
        idem_key: str,
        loan_loss_account_code: str,
    ) -> JournalEntry:
        """Post GL, update loan snapshot, publish event. Called directly or from executor."""
        # Resolve GL accounts.
        loan_loss_acct = await self._session.scalar(
            select(ChartOfAccount).where(ChartOfAccount.code == loan_loss_account_code)
        )
        if loan_loss_acct is None:
            raise ValueError(
                f"GL account '{loan_loss_account_code}' not found for loan loss expense"
            )

        # Dr loan_loss_expense / Cr gl_principal_receivable.
        ledger_svc = LedgerService(self._session)
        entry = await ledger_svc.post_journal_entry(
            reference=f"LOAN-WO-{loan.id}",
            description=f"Write-off: {reason}",
            posted_by=actor_id,
            idempotency_key=idem_key,
            lines=[
                {
                    "account_id": loan_loss_acct.id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
                {
                    "account_id": loan.gl_principal_receivable_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
            ],
        )

        # Update snapshot.
        loan.outstanding_principal = loan.outstanding_principal - amount
        loan.total_written_off = loan.total_written_off + amount
        if loan.outstanding_principal == Decimal("0"):
            loan.status = "written_off"

        await self._session.flush()

        # ── Release guarantor liens on write-off ─────────────────────────────
        from app.modules.credit.services.guarantor import GuarantorService  # noqa: PLC0415
        guarantor_svc = GuarantorService(self._session)
        await guarantor_svc.release_liens(loan_id=loan.id)

        await EventPublisher.publish(
            self._session,
            aggregate_type="loan",
            aggregate_id=loan.id,
            event_type="LoanWrittenOff",
            payload={
                "loan_id": str(loan.id),
                "amount": str(amount),
                "reason": reason,
                "journal_entry_id": str(entry.id),
            },
        )

        _log.info(
            "credit.loan.written_off",
            loan_id=str(loan.id),
            amount=str(amount),
            journal_entry_id=str(entry.id),
        )
        return entry

    async def recover(
        self,
        *,
        loan_id: uuid.UUID,
        amount: Decimal,
        reason: str,
        actor_id: uuid.UUID,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Post a write-off recovery entry.

        Restores outstanding_principal by amount, reduces total_written_off,
        transitions loan to in_arrears, reactivates guarantor liens.

        No maker-checker — the cash receipt is the authorizing event.
        """
        idem_key = f"loan-wor-{idempotency_key}"

        # Idempotency guard.
        existing_entry = await self._session.scalar(
            select(JournalEntry).where(JournalEntry.idempotency_key == idem_key)
        )
        if existing_entry is not None:
            debit = await LedgerService(self._session).get_debit_line(existing_entry.id)
            ensure_same_request((debit.sub_ledger_id, loan_id), (debit.debit_amount, amount))
            _log.info("credit.recover.idempotent_hit", idempotency_key=idempotency_key)
            return {"journal_entry_id": existing_entry.id}

        # Lock loan row.
        loan = await self._session.scalar(
            select(Loan).where(Loan.id == loan_id).with_for_update()
        )
        if loan is None:
            raise ValueError(f"Loan '{loan_id}' not found")

        if loan.status != "written_off":
            raise ValueError(
                f"Loan '{loan_id}' is not written_off (status={loan.status!r}). "
                "Only written_off loans can be recovered."
            )

        if amount <= Decimal("0"):
            raise ValueError(f"Recovery amount must be greater than 0, got {amount}")
        if amount > loan.total_written_off:
            raise ValueError(
                f"Recovery amount {amount} exceeds total_written_off "
                f"{loan.total_written_off} for loan '{loan_id}'"
            )

        if loan.gl_loan_loss_expense_id is None:
            raise ValueError(
                f"Loan '{loan_id}' has no gl_loan_loss_expense_id — cannot post recovery"
            )

        # GL: Dr principal_receivable / Cr loan_loss_expense.
        ledger_svc = LedgerService(self._session)
        entry = await ledger_svc.post_journal_entry(
            reference=f"LOAN-REC-{loan.id}",
            description=f"Write-off recovery: {reason}",
            posted_by=actor_id,
            idempotency_key=idem_key,
            lines=[
                {
                    "account_id": loan.gl_principal_receivable_id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
                {
                    "account_id": loan.gl_loan_loss_expense_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                    "sub_ledger_type": "loan",
                    "sub_ledger_id": loan.id,
                },
            ],
        )

        # Update snapshot.
        loan.outstanding_principal = loan.outstanding_principal + amount
        loan.total_written_off = loan.total_written_off - amount
        loan.status = "in_arrears"

        await self._session.flush()

        # Reactivate guarantor liens (no-op if no guarantors).
        from app.modules.credit.services.guarantor import GuarantorService  # noqa: PLC0415
        guarantor_svc = GuarantorService(self._session)
        await guarantor_svc.reactivate_liens(loan_id=loan.id, restored_amount=amount)

        await EventPublisher.publish(
            self._session,
            aggregate_type="loan",
            aggregate_id=loan.id,
            event_type="LoanRecoveryPosted",
            payload={
                "loan_id": str(loan.id),
                "amount": str(amount),
                "journal_entry_id": str(entry.id),
            },
        )

        _log.info(
            "credit.loan.recovery_posted",
            loan_id=str(loan.id),
            amount=str(amount),
            journal_entry_id=str(entry.id),
        )
        return {"journal_entry_id": entry.id}
