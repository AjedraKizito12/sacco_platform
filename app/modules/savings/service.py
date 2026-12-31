from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import func, select

from app.core.idempotency import ensure_same_request
from app.core.outbox.publisher import EventPublisher
from app.modules.ledger.reversible import CannotReverse, NothingToReverse, Reversal, Reversible
from app.modules.savings.models import SavingsAccount, SavingsProduct, SavingsTransaction

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

_ALLOW_NEGATIVE_MODULES: frozenset[str] = frozenset()  # extended by credit module


@dataclass
class SystemDebitResult:
    transaction_id: uuid.UUID | None
    journal_entry_id: uuid.UUID | None
    debited_amount: Decimal
    requested_amount: Decimal
    shortfall_amount: Decimal
    status: str  # 'full' | 'partial' | 'zero'

_log = structlog.get_logger(__name__)

# The single definition of which savings_transactions rows add to / subtract
# from a balance. EXTERNAL_* rows are written by the credit module (loan payout
# into savings, loan repayment from savings) and move the member's money just
# like a deposit/withdrawal. Every balance query in this module uses these two
# sets, matching the reporting statements' definition.
_CREDIT_TYPES: tuple[str, ...] = ("deposit", "SYSTEM_CREDIT", "EXTERNAL_CREDIT")
_DEBIT_TYPES: tuple[str, ...] = ("withdrawal", "SYSTEM_DEBIT", "EXTERNAL_DEBIT")

# What a row becomes when it is taken back.
_OPPOSITE = {
    **dict(zip(_CREDIT_TYPES, _DEBIT_TYPES, strict=True)),
    **dict(zip(_DEBIT_TYPES, _CREDIT_TYPES, strict=True)),
}
# The rest are half of a fee payment, loan payout or repayment.
REVERSIBLE_TYPES = ("deposit", "withdrawal")
_PLAIN_NAMES = {"SYSTEM_DEBIT": "fee payment", "EXTERNAL_DEBIT": "loan repayment"}


def reversal_narration(transaction_type: str, posted_at: datetime) -> str:
    name = _PLAIN_NAMES.get(transaction_type, transaction_type)
    return f"Reversal of {name} of {posted_at:%d %b %Y}"


class SavingsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Savings Products ──────────────────────────────────────────────────────

    async def create_product(
        self,
        *,
        name: str,
        interest_rate: Decimal,
        liability_account_id: uuid.UUID,
        minimum_balance: Decimal = Decimal("0"),
    ) -> SavingsProduct:
        if interest_rate < 0:
            raise ValueError("interest_rate must be >= 0")
        if minimum_balance < 0:
            raise ValueError("minimum_balance must be >= 0")

        from app.modules.ledger.service import LedgerService

        await LedgerService(self._session).require_usable_account(
            liability_account_id, "savings_liability"
        )

        product = SavingsProduct(
            name=name,
            interest_rate=interest_rate,
            liability_account_id=liability_account_id,
            minimum_balance=minimum_balance,
        )
        self._session.add(product)
        await self._session.flush()
        _log.info("savings_product.created", name=name, interest_rate=str(interest_rate))
        return product

    async def list_products(
        self, *, include_inactive: bool = False
    ) -> list[SavingsProduct]:
        q = select(SavingsProduct).order_by(SavingsProduct.name)
        if not include_inactive:
            q = q.where(SavingsProduct.is_active.is_(True))
        result = await self._session.execute(q)
        return list(result.scalars().all())

    async def get_product(self, product_id: uuid.UUID) -> SavingsProduct:
        product = await self._session.get(SavingsProduct, product_id)
        if product is None:
            raise ValueError(f"Savings product '{product_id}' not found")
        return product

    # ── Savings Accounts ──────────────────────────────────────────────────────

    async def open_account(
        self,
        *,
        member_id: uuid.UUID,
        savings_product_id: uuid.UUID,
    ) -> SavingsAccount:
        product = await self._session.get(SavingsProduct, savings_product_id)
        if product is None or not product.is_active:
            raise ValueError(
                f"Savings product '{savings_product_id}' not found or inactive"
            )

        existing = await self._session.scalar(
            select(SavingsAccount).where(
                SavingsAccount.member_id == member_id,
                SavingsAccount.savings_product_id == savings_product_id,
            )
        )
        if existing is not None:
            raise ValueError(
                f"Savings account already exists for member '{member_id}' "
                f"and product '{savings_product_id}'"
            )

        account = SavingsAccount(
            member_id=member_id,
            savings_product_id=savings_product_id,
            product_name=product.name,
            interest_rate=product.interest_rate,
            minimum_balance=product.minimum_balance,
            liability_account_id=product.liability_account_id,
        )
        self._session.add(account)
        await self._session.flush()
        _log.info(
            "savings_account.opened",
            member_id=str(member_id),
            savings_product_id=str(savings_product_id),
        )
        return account

    async def get_account(self, savings_account_id: uuid.UUID) -> SavingsAccount:
        account = await self._session.get(SavingsAccount, savings_account_id)
        if account is None:
            raise ValueError(f"Savings account '{savings_account_id}' not found")
        return account

    async def list_accounts(
        self, *, member_id: uuid.UUID | None = None
    ) -> list[SavingsAccount]:
        q = select(SavingsAccount).order_by(
            SavingsAccount.product_name, SavingsAccount.id
        )
        if member_id is not None:
            q = q.where(SavingsAccount.member_id == member_id)
        result = await self._session.execute(q)
        return list(result.scalars().all())

    # ── Balance ───────────────────────────────────────────────────────────────

    async def get_balance(self, savings_account_id: uuid.UUID) -> Decimal:
        """Derive balance from savings_transactions. Never stored.

        balance = SUM(credit-type amounts) - SUM(debit-type amounts), using
        ``_CREDIT_TYPES`` / ``_DEBIT_TYPES``.
        """
        await self.get_account(savings_account_id)

        deposits = await self._session.scalar(
            select(func.coalesce(func.sum(SavingsTransaction.amount), Decimal("0"))).where(
                SavingsTransaction.savings_account_id == savings_account_id,
                SavingsTransaction.transaction_type.in_(_CREDIT_TYPES),
            )
        ) or Decimal("0")

        withdrawals = await self._session.scalar(
            select(func.coalesce(func.sum(SavingsTransaction.amount), Decimal("0"))).where(
                SavingsTransaction.savings_account_id == savings_account_id,
                SavingsTransaction.transaction_type.in_(_DEBIT_TYPES),
            )
        ) or Decimal("0")

        return Decimal(str(deposits)) - Decimal(str(withdrawals))

    async def total_balance_all_accounts(self) -> Decimal:
        """Net savings balance across every account in the tenant.

        Read-only aggregate for the tenant dashboard. Uses the same
        credit/debit transaction-type definition as ``get_balance``
        (``_CREDIT_TYPES`` / ``_DEBIT_TYPES``) so the total equals the sum of
        the per-account balances shown elsewhere.
        """
        from sqlalchemy import case

        signed = func.sum(
            case(
                (
                    SavingsTransaction.transaction_type.in_(_CREDIT_TYPES),
                    SavingsTransaction.amount,
                ),
                (
                    SavingsTransaction.transaction_type.in_(_DEBIT_TYPES),
                    -SavingsTransaction.amount,
                ),
                else_=Decimal("0"),
            )
        )
        total = await self._session.scalar(
            select(func.coalesce(signed, Decimal("0")))
        )
        return Decimal(str(total or 0))

    async def monthly_net_movements(
        self, *, since: datetime
    ) -> dict[str, Decimal]:
        """Net savings movement per calendar month, keyed ``YYYY-MM``.

        Uses the same credit/debit definition as ``total_balance_all_accounts``
        (``_CREDIT_TYPES`` / ``_DEBIT_TYPES``) so the running balance derived from these months
        reconciles with the dashboard's headline total. Only transactions with
        ``posted_at >= since`` are counted.
        """
        from sqlalchemy import case  # noqa: PLC0415

        month = func.to_char(
            func.date_trunc("month", SavingsTransaction.posted_at), "YYYY-MM"
        )
        signed = func.sum(
            case(
                (
                    SavingsTransaction.transaction_type.in_(_CREDIT_TYPES),
                    SavingsTransaction.amount,
                ),
                (
                    SavingsTransaction.transaction_type.in_(_DEBIT_TYPES),
                    -SavingsTransaction.amount,
                ),
                else_=Decimal("0"),
            )
        )
        rows = await self._session.execute(
            select(month.label("month"), signed.label("net"))
            .where(SavingsTransaction.posted_at >= since)
            .group_by(month)
        )
        return {row.month: Decimal(str(row.net or 0)) for row in rows.all()}

    async def get_available_balance(self, savings_account_id: uuid.UUID) -> Decimal:
        """Raw balance minus any active guarantor liens on this account."""
        raw = await self.get_balance(savings_account_id)

        # Local import avoids circular dependency (credit imports savings).
        from sqlalchemy import func as sa_func  # noqa: PLC0415

        from app.modules.credit.models import LoanGuarantorLien

        result = await self._session.execute(
            select(sa_func.coalesce(sa_func.sum(LoanGuarantorLien.current_lien), Decimal("0")))
            .where(LoanGuarantorLien.savings_account_id == savings_account_id)
            .where(LoanGuarantorLien.is_active.is_(True))
        )
        total_lien: Decimal = result.scalar_one()
        return raw - total_lien

    async def list_accounts_with_balances(
        self, *, member_id: uuid.UUID
    ) -> list[tuple[SavingsAccount, Decimal, Decimal]]:
        """List a member's accounts each with (gross balance, available balance).

        Available balance is lien-aware (``get_available_balance``). Read-only
        helper for the member self-service portal; a member holds only a handful
        of accounts so the per-account derivation is acceptable.
        """
        accounts = await self.list_accounts(member_id=member_id)
        out: list[tuple[SavingsAccount, Decimal, Decimal]] = []
        for account in accounts:
            balance = await self.get_balance(account.id)
            available = await self.get_available_balance(account.id)
            out.append((account, balance, available))
        return out

    # ── Transactions ──────────────────────────────────────────────────────────

    async def list_transactions(
        self, savings_account_id: uuid.UUID
    ) -> list[SavingsTransaction]:
        await self.get_account(savings_account_id)
        result = await self._session.execute(
            select(SavingsTransaction)
            .where(SavingsTransaction.savings_account_id == savings_account_id)
            .order_by(SavingsTransaction.posted_at)
        )
        return list(result.scalars().all())

    # ── Deposit ───────────────────────────────────────────────────────────────

    async def deposit(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        payment_account_id: uuid.UUID,
        posted_by: uuid.UUID,
        idempotency_key: str,
        narration: str | None = None,
    ) -> SavingsTransaction:
        """Deposit funds directly (no maker-checker). Posts a balanced GL entry.

        GL: DEBIT payment_account (cash/bank), CREDIT account.liability_account_id.
        Idempotent: an exact repeat returns the existing transaction. The same key
        with another account or amount raises IdempotencyConflict (the narration
        is not compared: it doesn't change what was recorded).
        """
        from app.modules.ledger.service import LedgerService

        ledger_svc = LedgerService(self._session)
        # Not filtered by account: the key is unique across all of them.
        existing = await self._session.scalar(
            select(SavingsTransaction).where(
                SavingsTransaction.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            debit = await ledger_svc.get_debit_line(existing.journal_entry_id)
            ensure_same_request(
                (existing.transaction_type, "deposit"),
                (existing.savings_account_id, savings_account_id),
                (existing.amount, amount),
                (debit.account_id, payment_account_id),
            )
            _log.info("savings.deposit.idempotent_hit", idempotency_key=idempotency_key)
            return existing

        account = await self.get_account(savings_account_id)
        await ledger_svc.require_usable_account(payment_account_id, "cash_payment")

        entry = await ledger_svc.post_journal_entry(
            reference=f"SAV-DEP-{savings_account_id}",
            description=f"Savings deposit: {amount}",
            posted_by=posted_by,
            idempotency_key=f"savings-deposit-{idempotency_key}",
            lines=[
                {
                    "account_id": payment_account_id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                },
                {
                    "account_id": account.liability_account_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                },
            ],
        )

        txn = SavingsTransaction(
            savings_account_id=savings_account_id,
            transaction_type="deposit",
            amount=amount,
            narration=narration,
            journal_entry_id=entry.id,
            posted_by=posted_by,
            idempotency_key=idempotency_key,
        )
        self._session.add(txn)
        await self._session.flush()
        await EventPublisher.publish(
            self._session,
            aggregate_type="savings_account",
            aggregate_id=savings_account_id,
            event_type="SavingsDepositPosted",
            payload={
                "transaction_id": str(txn.id),
                "member_id": str(account.member_id),
                "product_name": account.product_name,
                "amount": str(amount),
            },
        )
        _log.info(
            "savings.deposited",
            savings_account_id=str(savings_account_id),
            amount=str(amount),
        )
        return txn

    # ── Withdrawal (Maker-Checker) ────────────────────────────────────────────

    async def check_withdrawal(
        self, savings_account_id: uuid.UUID, amount: Decimal, *, lock: bool = False
    ) -> None:
        """Raise ValueError unless ``amount`` can leave this account now.

        Savings pledged as a loan guarantee cannot be withdrawn. Checked when the
        withdrawal is requested and again, with ``lock=True``, when it is approved:
        other money may have left the account in between.
        """
        if lock:
            await self._session.execute(
                select(SavingsAccount.id)
                .where(SavingsAccount.id == savings_account_id)
                .with_for_update()
            )
        account = await self.get_account(savings_account_id)
        available = await self.get_available_balance(savings_account_id)
        if amount > available:
            raise ValueError(
                f"Insufficient balance: requested {amount}, available {available}"
            )
        remaining = await self.get_balance(savings_account_id) - amount
        if remaining < account.minimum_balance:
            raise ValueError(
                f"Withdrawal would breach minimum balance: "
                f"balance after withdrawal {remaining} < minimum {account.minimum_balance}"
            )

    async def lock_accounts(self, savings_account_ids: list[uuid.UUID]) -> None:
        """Hold these accounts until the transaction ends, so that nothing else can
        pledge or spend their savings meanwhile.

        Always locked in id order, so that two callers can't wait for each other.
        FOR NO KEY UPDATE still lets other transactions credit the accounts.
        """
        await self._session.execute(
            select(SavingsAccount.id)
            .where(SavingsAccount.id.in_(savings_account_ids))
            .order_by(SavingsAccount.id)
            .with_for_update(key_share=True)
        )

    async def submit_withdrawal(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        payment_account_id: uuid.UUID,
        submitted_by: uuid.UUID,
        idempotency_key: str,
        narration: str | None = None,
    ) -> uuid.UUID:
        """Submit a savings withdrawal for maker-checker approval.

        Validates that (current_balance - amount) >= account.minimum_balance.
        Returns the approval_request.id.
        Idempotent: an exact repeat returns the existing request.id; the same key
        with other details raises IdempotencyConflict.
        """
        account = await self.get_account(savings_account_id)

        from sqlalchemy import select as sa_select

        from app.modules.maker_checker.models.tenant import TenantApprovalRequest

        existing_req = await self._session.scalar(
            sa_select(TenantApprovalRequest).where(
                TenantApprovalRequest.operation_type == "savings.withdraw",
                TenantApprovalRequest.payload["idempotency_key"].astext == idempotency_key,
            )
        )
        if existing_req is not None:
            recorded = existing_req.payload
            ensure_same_request(
                (recorded["savings_account_id"], str(savings_account_id)),
                (Decimal(recorded["amount"]), amount),
                (recorded["payment_account_id"], str(payment_account_id)),
            )
            _log.info(
                "savings.withdrawal.idempotent_hit", idempotency_key=idempotency_key
            )
            return existing_req.id

        from app.modules.ledger.service import LedgerService

        await LedgerService(self._session).require_usable_account(
            payment_account_id, "cash_payment"
        )

        await self.check_withdrawal(savings_account_id, amount)

        from app.modules.maker_checker.service import ApprovalService

        payload = {
            "savings_account_id": str(savings_account_id),
            "amount": str(amount),
            "payment_account_id": str(payment_account_id),
            "liability_account_id": str(account.liability_account_id),
            "posted_by": str(submitted_by),
            "narration": narration,
            "idempotency_key": idempotency_key,
        }

        approval_svc = ApprovalService(self._session)
        request = await approval_svc.submit(
            operation_type="savings.withdraw",
            payload=payload,
            requested_by=submitted_by,
        )
        _log.info(
            "savings.withdrawal_submitted",
            savings_account_id=str(savings_account_id),
            amount=str(amount),
            approval_id=str(request.id),
        )
        return request.id

    # ── Reversal ──────────────────────────────────────────────────────────────

    async def check_reversal(self, transaction_id: uuid.UUID) -> Reversible:
        """Lock the account, then return the deposit or withdrawal if it can be reversed.

        A deposit is taken back only from money that is still there and not pledged as
        a guarantee. The product's minimum balance doesn't apply: it limits what a
        member takes out, and this money should never have been in.
        """
        txn = await self._session.get(SavingsTransaction, transaction_id)
        if txn is None:
            raise NothingToReverse
        await self.lock_accounts([txn.savings_account_id])

        from app.modules.ledger.service import LedgerService

        await LedgerService(self._session).require_not_reversed(txn.journal_entry_id)
        if txn.transaction_type not in REVERSIBLE_TYPES:
            raise CannotReverse(
                "This movement belongs to a fee or a loan. Reverse the fee payment or the "
                "loan repayment instead."
            )
        account = await self.get_account(txn.savings_account_id)
        if txn.transaction_type == "deposit":
            available = await self.get_available_balance(account.id)
            if available < txn.amount:
                raise CannotReverse(
                    f"This deposit of {txn.amount:,.2f} can't be reversed: only "
                    f"{max(available, Decimal('0')):,.2f} is still free in the account. The "
                    "rest has been spent or is held as a loan guarantee."
                )
        return Reversible(
            transaction_id=txn.id,
            journal_entry_id=txn.journal_entry_id,
            member_id=account.member_id,
            amount=txn.amount,
            label=f"Savings {txn.transaction_type}",
            posted_at=txn.posted_at,
        )

    async def reverse(
        self, transaction_id: uuid.UUID, *, reason: str, posted_by: uuid.UUID
    ) -> Reversal:
        """Take back a deposit or withdrawal. Only from an approved reversal."""
        subject = await self.check_reversal(transaction_id)

        from app.modules.ledger.service import LedgerService

        entry = await LedgerService(self._session).reverse_journal_entry(
            subject.journal_entry_id, reason=reason, posted_by=posted_by
        )
        row = await self.record_reversal(
            original_entry_id=subject.journal_entry_id,
            reversal_entry_id=entry.id,
            posted_by=posted_by,
        )
        return Reversal(transaction_id=row.id, journal_entry_id=entry.id)

    async def record_reversal(
        self,
        *,
        original_entry_id: uuid.UUID,
        reversal_entry_id: uuid.UUID,
        posted_by: uuid.UUID,
    ) -> SavingsTransaction:
        """Write the opposite of the savings row a journal entry belongs to.

        The ledger entry has ALREADY been posted. Also used when a fee or a loan
        repayment that was taken from savings is reversed. The balance queries need no
        special case: the row is of the ordinary opposite type.
        NOT callable from API routes.
        """
        original = (
            await self._session.scalars(
                select(SavingsTransaction).where(
                    SavingsTransaction.journal_entry_id == original_entry_id
                )
            )
        ).one()
        row = SavingsTransaction(
            savings_account_id=original.savings_account_id,
            transaction_type=_OPPOSITE[original.transaction_type],
            amount=original.amount,
            # Members see this. The reason is for staff and stays on the ledger entry.
            narration=reversal_narration(original.transaction_type, original.posted_at),
            journal_entry_id=reversal_entry_id,
            posted_by=posted_by,
            idempotency_key=f"reversal-{original.id}",
            source_module=original.source_module,
            source_id=original.source_id,
            reason="REFUND" if original.reason is not None else None,
        )
        self._session.add(row)
        await self._session.flush()
        _log.info(
            "savings.reversed",
            savings_account_id=str(original.savings_account_id),
            transaction_id=str(original.id),
            amount=str(original.amount),
        )
        return row

    # ── System-initiated debits/credits ───────────────────────────────────────

    async def get_primary_account_for_member(
        self, member_id: uuid.UUID
    ) -> SavingsAccount | None:
        """Return the member's oldest savings account, or None."""
        result = await self._session.scalar(
            select(SavingsAccount)
            .where(SavingsAccount.member_id == member_id)
            .order_by(SavingsAccount.created_at, SavingsAccount.id)
            .limit(1)
        )
        return result

    async def system_debit(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        reason: str,
        source_module: str,
        source_id: uuid.UUID,
        actor: uuid.UUID,
        idempotency_key: str,
        contra_account_id: uuid.UUID,
        narration: str | None = None,
        on_insufficient_funds: str = "fail",
    ) -> SystemDebitResult:
        """System-initiated debit. NOT callable from API routes.

        on_insufficient_funds:
          'fail'    — raise ValueError if balance < amount (default)
          'partial' — debit min(balance, amount); return shortfall
          'allow_negative' — restricted to modules in _ALLOW_NEGATIVE_MODULES

        Note on idempotency replay: if idempotency_key was already processed, returns
        a SystemDebitResult reconstructed from the existing transaction. On replay,
        requested_amount == debited_amount and shortfall_amount == 0 regardless of
        the original shortfall (the SavingsTransaction row does not store requested_amount).
        Callers must not rely on shortfall_amount/status fields of a replayed result.
        """
        if (
            on_insufficient_funds == "allow_negative"
            and source_module not in _ALLOW_NEGATIVE_MODULES
        ):
            raise ValueError(
                f"'allow_negative' is not permitted for source_module='{source_module}'"
            )

        # Idempotency guard.
        existing = await self._session.scalar(
            select(SavingsTransaction).where(
                SavingsTransaction.idempotency_key == idempotency_key,
                SavingsTransaction.savings_account_id == savings_account_id,
            )
        )
        if existing is not None:
            _log.info("savings.system_debit.idempotent_hit", idempotency_key=idempotency_key)
            return SystemDebitResult(
                transaction_id=existing.id,
                journal_entry_id=existing.journal_entry_id,
                debited_amount=existing.amount,
                requested_amount=existing.amount,
                shortfall_amount=Decimal("0"),
                status="full",
            )

        account = await self.get_account(savings_account_id)
        balance = await self.get_balance(savings_account_id)

        if on_insufficient_funds == "fail" and balance < amount:
            raise ValueError(
                f"Insufficient balance for system_debit: "
                f"requested {amount}, available {balance}"
            )

        if on_insufficient_funds == "partial" and balance <= Decimal("0"):
            return SystemDebitResult(
                transaction_id=None,
                journal_entry_id=None,
                debited_amount=Decimal("0"),
                requested_amount=amount,
                shortfall_amount=amount,
                status="zero",
            )

        # NOTE: partial mode intentionally ignores minimum_balance.
        # System-initiated fee collection must be able to drain savings below the
        # product minimum — the minimum_balance constraint applies to user withdrawals only.
        actual_amount = amount if on_insufficient_funds != "partial" else min(balance, amount)

        from app.modules.ledger.service import LedgerService

        ledger_svc = LedgerService(self._session)
        entry = await ledger_svc.post_journal_entry(
            reference=f"SYS-DEB-{savings_account_id}",
            description=narration or f"System debit: {reason}",
            posted_by=actor,
            idempotency_key=f"sys-debit-{idempotency_key}",
            lines=[
                {
                    "account_id": account.liability_account_id,
                    "debit_amount": actual_amount,
                    "credit_amount": Decimal("0"),
                },
                {
                    "account_id": contra_account_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": actual_amount,
                },
            ],
        )

        txn = SavingsTransaction(
            savings_account_id=savings_account_id,
            transaction_type="SYSTEM_DEBIT",
            amount=actual_amount,
            narration=narration,
            journal_entry_id=entry.id,
            posted_by=actor,
            idempotency_key=idempotency_key,
            source_module=source_module,
            source_id=source_id,
            reason=reason,
        )
        self._session.add(txn)
        await self._session.flush()

        shortfall = amount - actual_amount
        _log.info(
            "savings.system_debit",
            savings_account_id=str(savings_account_id),
            amount=str(actual_amount),
            reason=reason,
            source_module=source_module,
        )
        return SystemDebitResult(
            transaction_id=txn.id,
            journal_entry_id=entry.id,
            debited_amount=actual_amount,
            requested_amount=amount,
            shortfall_amount=shortfall,
            status="full" if shortfall == Decimal("0") else "partial",
        )

    async def system_credit(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        reason: str,
        source_module: str,
        source_id: uuid.UUID,
        actor: uuid.UUID,
        idempotency_key: str,
        contra_account_id: uuid.UUID,
        narration: str | None = None,
    ) -> SavingsTransaction:
        """System-initiated credit. NOT callable from API routes."""
        # Idempotency guard.
        existing = await self._session.scalar(
            select(SavingsTransaction).where(
                SavingsTransaction.idempotency_key == idempotency_key,
                SavingsTransaction.savings_account_id == savings_account_id,
            )
        )
        if existing is not None:
            _log.info("savings.system_credit.idempotent_hit", idempotency_key=idempotency_key)
            return existing

        account = await self.get_account(savings_account_id)

        from app.modules.ledger.service import LedgerService

        ledger_svc = LedgerService(self._session)
        entry = await ledger_svc.post_journal_entry(
            reference=f"SYS-CRD-{savings_account_id}",
            description=narration or f"System credit: {reason}",
            posted_by=actor,
            idempotency_key=f"sys-credit-{idempotency_key}",
            lines=[
                {
                    "account_id": contra_account_id,
                    "debit_amount": amount,
                    "credit_amount": Decimal("0"),
                },
                {
                    "account_id": account.liability_account_id,
                    "debit_amount": Decimal("0"),
                    "credit_amount": amount,
                },
            ],
        )

        txn = SavingsTransaction(
            savings_account_id=savings_account_id,
            transaction_type="SYSTEM_CREDIT",
            amount=amount,
            narration=narration,
            journal_entry_id=entry.id,
            posted_by=actor,
            idempotency_key=idempotency_key,
            source_module=source_module,
            source_id=source_id,
            reason=reason,
        )
        self._session.add(txn)
        await self._session.flush()
        _log.info(
            "savings.system_credit",
            savings_account_id=str(savings_account_id),
            amount=str(amount),
            reason=reason,
        )
        return txn

    async def record_external_credit(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        journal_entry_id: uuid.UUID,
        source_module: str,
        source_id: uuid.UUID,
        narration: str | None = None,
        idempotency_key: str,
    ) -> SavingsTransaction:
        """Record a credit to a savings account made by an external module.

        The GL entry has ALREADY been posted by the calling module (e.g. credit).
        This method only writes the savings_transactions statement row.
        NOT callable from API routes.
        """
        existing = await self._session.scalar(
            select(SavingsTransaction).where(
                SavingsTransaction.idempotency_key == idempotency_key,
                SavingsTransaction.savings_account_id == savings_account_id,
            )
        )
        if existing is not None:
            _log.info(
                "savings.record_external_credit.idempotent_hit",
                idempotency_key=idempotency_key,
            )
            return existing

        await self.get_account(savings_account_id)  # existence check

        txn = SavingsTransaction(
            savings_account_id=savings_account_id,
            transaction_type="EXTERNAL_CREDIT",
            amount=amount,
            narration=narration,
            journal_entry_id=journal_entry_id,
            posted_by=uuid.UUID("00000000-0000-0000-0000-000000000000"),
            idempotency_key=idempotency_key,
            source_module=source_module,
            source_id=source_id,
        )
        self._session.add(txn)
        await self._session.flush()
        _log.info(
            "savings.external_credit_recorded",
            savings_account_id=str(savings_account_id),
            amount=str(amount),
            source_module=source_module,
        )
        return txn

    async def record_external_debit(
        self,
        *,
        savings_account_id: uuid.UUID,
        amount: Decimal,
        journal_entry_id: uuid.UUID,
        source_module: str,
        source_id: uuid.UUID,
        narration: str | None = None,
        idempotency_key: str,
    ) -> SavingsTransaction:
        """Record a debit from a savings account made by an external module.

        The GL entry has ALREADY been posted by the calling module (e.g. credit).
        This method only writes the savings_transactions statement row.
        NOT callable from API routes.
        """
        existing = await self._session.scalar(
            select(SavingsTransaction).where(
                SavingsTransaction.idempotency_key == idempotency_key,
                SavingsTransaction.savings_account_id == savings_account_id,
            )
        )
        if existing is not None:
            _log.info(
                "savings.record_external_debit.idempotent_hit",
                idempotency_key=idempotency_key,
            )
            return existing

        await self.get_account(savings_account_id)  # existence check

        txn = SavingsTransaction(
            savings_account_id=savings_account_id,
            transaction_type="EXTERNAL_DEBIT",
            amount=amount,
            narration=narration,
            journal_entry_id=journal_entry_id,
            posted_by=uuid.UUID("00000000-0000-0000-0000-000000000000"),
            idempotency_key=idempotency_key,
            source_module=source_module,
            source_id=source_id,
        )
        self._session.add(txn)
        await self._session.flush()
        _log.info(
            "savings.external_debit_recorded",
            savings_account_id=str(savings_account_id),
            amount=str(amount),
            source_module=source_module,
        )
        return txn
