from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import ARRAY, UUID, any_, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ledger.account_rules import (
    ACCOUNT_USES,
    PURPOSE_TYPES,
    AccountUse,
    is_usable,
)
from app.modules.ledger.models import ChartOfAccount, JournalEntry, JournalLine
from app.modules.ledger.numbering import next_account_code
from app.modules.ledger.reversible import CannotReverse

if TYPE_CHECKING:
    from collections.abc import Iterable

_VALID_ACCOUNT_TYPES = frozenset({"asset", "liability", "equity", "income", "expense"})
_DEBIT_NORMAL = frozenset({"asset", "expense"})

_log = structlog.get_logger(__name__)


class LedgerService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ── Chart of Accounts ─────────────────────────────────────────────────────

    async def create_account(
        self,
        *,
        code: str | None = None,
        name: str,
        account_type: str,
        created_by: uuid.UUID,
        parent_id: uuid.UUID | None = None,
        description: str | None = None,
        purpose: str | None = None,
    ) -> ChartOfAccount:
        """Add an account. Without a ``code`` the system assigns the next free one."""
        if account_type not in _VALID_ACCOUNT_TYPES:
            raise ValueError(
                f"Invalid account_type '{account_type}'. "
                f"Must be one of: {sorted(_VALID_ACCOUNT_TYPES)}"
            )

        if purpose is not None and account_type not in PURPOSE_TYPES.get(purpose, ()):
            raise ValueError(f"Purpose '{purpose}' does not fit an account of type '{account_type}'")

        parent = await self.get_account(parent_id) if parent_id is not None else None
        if code is None:
            code = await self._next_account_code(
                name=name, account_type=account_type, parent=parent
            )
        else:
            existing = await self._session.scalar(
                select(ChartOfAccount).where(ChartOfAccount.code == code)
            )
            if existing is not None:
                raise ValueError(f"Account with code '{code}' already exists")

        account = ChartOfAccount(
            code=code,
            name=name,
            account_type=account_type,
            purpose=purpose,
            parent_id=parent_id,
            description=description,
        )
        self._session.add(account)
        await self._session.flush()
        _log.info("account.created", code=code, account_type=account_type)
        return account

    async def _next_account_code(
        self, *, name: str, account_type: str, parent: ChartOfAccount | None
    ) -> str:
        if parent is not None and parent.account_type != account_type:
            raise ValueError(
                f"Parent account '{parent.code}' is of type '{parent.account_type}', "
                f"not '{account_type}'"
            )
        # One at a time per tenant, so two operators can't be given the same code.
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(current_schema() || '.account_code'))")
        )
        # A typed code used to stop a resubmitted form from adding the account
        # twice. The name does that now.
        duplicate = await self._session.scalar(
            select(ChartOfAccount.code).where(
                func.lower(ChartOfAccount.name) == name.strip().lower(),
                ChartOfAccount.account_type == account_type,
            )
        )
        if duplicate is not None:
            raise ValueError(f"Account '{duplicate}' named '{name}' already exists")
        taken = set((await self._session.scalars(select(ChartOfAccount.code))).all())
        return next_account_code(
            account_type=account_type,
            parent_code=parent.code if parent is not None else None,
            taken=taken,
        )

    async def require_usable_account(
        self, account_id: uuid.UUID, use: AccountUse
    ) -> ChartOfAccount:
        """The account, if it may be used this way (see account_rules)."""
        return self._check_usable(await self.get_account(account_id), use)

    async def require_usable_code(self, code: str, use: AccountUse) -> ChartOfAccount:
        account = await self._session.scalar(
            select(ChartOfAccount).where(ChartOfAccount.code == code)
        )
        if account is None:
            raise ValueError(f"GL account '{code}' not found")
        return self._check_usable(account, use)

    async def find_only_account_for(self, use: AccountUse) -> ChartOfAccount | None:
        """The account set aside for this use, when there is exactly one."""
        matches = [
            a
            for a in await self.list_accounts()
            if a.purpose is not None
            and is_usable(use, account_type=a.account_type, purpose=a.purpose)
        ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _check_usable(account: ChartOfAccount, use: AccountUse) -> ChartOfAccount:
        label = f"{account.code} — {account.name}"
        if not account.is_active:
            raise ValueError(f"Ledger account '{label}' is not active")
        if not is_usable(use, account_type=account.account_type, purpose=account.purpose):
            raise ValueError(
                f"Ledger account '{label}' can't be used for {ACCOUNT_USES[use].label}"
            )
        return account

    async def list_accounts(
        self, *, include_inactive: bool = False
    ) -> list[ChartOfAccount]:
        q = select(ChartOfAccount).order_by(ChartOfAccount.code)
        if not include_inactive:
            q = q.where(ChartOfAccount.is_active.is_(True))
        result = await self._session.execute(q)
        return list(result.scalars().all())

    async def get_account(self, account_id: uuid.UUID) -> ChartOfAccount:
        account = await self._session.get(ChartOfAccount, account_id)
        if account is None:
            raise ValueError(f"Account '{account_id}' not found")
        return account

    # ── Journal Entries ───────────────────────────────────────────────────────

    async def post_journal_entry(
        self,
        *,
        reference: str,
        description: str,
        posted_by: uuid.UUID,
        idempotency_key: str,
        lines: list[dict[str, Any]],
        reversal_of_id: uuid.UUID | None = None,
        reversal_reason: str | None = None,
    ) -> JournalEntry:
        """Post a balanced double-entry journal.

        ``reversal_*`` are for ``reverse_journal_entry`` only.

        lines: list of dicts with keys:
            account_id: uuid.UUID
            debit_amount: Decimal  (>= 0; exactly one of debit/credit must be > 0)
            credit_amount: Decimal (>= 0)
            description: str | None  (optional)

        Raises ValueError if debits != credits or fewer than 2 lines.
        Returns existing entry if idempotency_key already used.
        """
        existing = await self._session.scalar(
            select(JournalEntry).where(JournalEntry.idempotency_key == idempotency_key)
        )
        if existing is not None:
            _log.info("journal.idempotent_hit", idempotency_key=idempotency_key)
            return existing

        if len(lines) < 2:
            raise ValueError("Journal entry must have at least 2 lines")

        total_debit = sum(Decimal(str(ln["debit_amount"])) for ln in lines)
        total_credit = sum(Decimal(str(ln["credit_amount"])) for ln in lines)
        if total_debit != total_credit:
            raise ValueError(
                f"Journal entry is not balanced: "
                f"debits={total_debit}, credits={total_credit}"
            )

        entry = JournalEntry(
            reference=reference,
            description=description,
            posted_by=posted_by,
            idempotency_key=idempotency_key,
            reversal_of_id=reversal_of_id,
            reversal_reason=reversal_reason,
        )
        self._session.add(entry)
        await self._session.flush()  # populate entry.id

        for ln in lines:
            sub_ledger_id_val = ln.get("sub_ledger_id")
            self._session.add(
                JournalLine(
                    journal_entry_id=entry.id,
                    account_id=uuid.UUID(str(ln["account_id"])),
                    debit_amount=Decimal(str(ln["debit_amount"])),
                    credit_amount=Decimal(str(ln["credit_amount"])),
                    description=ln.get("description"),
                    sub_ledger_type=ln.get("sub_ledger_type"),
                    sub_ledger_id=uuid.UUID(str(sub_ledger_id_val)) if sub_ledger_id_val is not None else None,
                )
            )

        await self._session.flush()
        await self._session.refresh(entry, attribute_names=["lines"])
        _log.info(
            "journal.posted",
            reference=reference,
            idempotency_key=idempotency_key,
            total=str(total_debit),
        )
        return entry

    # ── Reversal ──────────────────────────────────────────────────────────────

    async def reversal_links(self, entry_ids: Iterable[uuid.UUID]) -> list[JournalEntry]:
        """The reversing entries that touch ``entry_ids``, from either side."""
        # One array, not IN: the ledger list may hold more ids than a query takes.
        ids = any_(cast(list(entry_ids), ARRAY(UUID(as_uuid=True))))
        rows = await self._session.scalars(
            select(JournalEntry).where(
                JournalEntry.reversal_of_id.is_not(None),
                (JournalEntry.id == ids) | (JournalEntry.reversal_of_id == ids),
            )
        )
        return list(rows.all())

    async def require_not_reversed(self, entry_id: uuid.UUID) -> None:
        for link in await self.reversal_links([entry_id]):
            if link.id == entry_id:
                raise CannotReverse("This entry is itself a reversal and can't be reversed.")
            raise CannotReverse("This has already been reversed.")

    async def reverse_journal_entry(
        self, entry_id: uuid.UUID, *, reason: str, posted_by: uuid.UUID
    ) -> JournalEntry:
        """Post the exact opposite of an entry, dated today and linked to it.

        Not callable from API routes: the module that owns the transaction calls it
        from its approved reversal, after locking the account, fee or loan. Without
        that lock two reversals would meet at ``uq_je_reversal_of``.
        """
        await self.require_not_reversed(entry_id)
        original = await self.get_journal_entry(entry_id)
        return await self.post_journal_entry(
            reference=f"REV-{original.reference}",
            description=f"Reversal: {original.description}",
            posted_by=posted_by,
            idempotency_key=f"reversal-{original.id}",
            lines=[
                {
                    "account_id": line.account_id,
                    "debit_amount": line.credit_amount,
                    "credit_amount": line.debit_amount,
                    "description": line.description,
                    "sub_ledger_type": line.sub_ledger_type,
                    "sub_ledger_id": line.sub_ledger_id,
                }
                for line in original.lines
            ],
            reversal_of_id=original.id,
            reversal_reason=reason,
        )

    async def list_journal_entries(self) -> list[JournalEntry]:
        result = await self._session.execute(
            select(JournalEntry).order_by(JournalEntry.posted_at.desc())
        )
        return list(result.scalars().all())

    async def get_journal_entry(self, entry_id: uuid.UUID) -> JournalEntry:
        entry = await self._session.get(JournalEntry, entry_id)
        if entry is None:
            raise ValueError(f"Journal entry '{entry_id}' not found")
        return entry

    # ── Balance Derivation ────────────────────────────────────────────────────

    # ── Maker-Checker ─────────────────────────────────────────────────────────

    async def submit_manual_entry(
        self,
        *,
        reference: str | None = None,
        description: str,
        submitted_by: uuid.UUID,
        idempotency_key: str,
        lines: list[dict[str, Any]],
    ) -> tuple[uuid.UUID, str]:
        """Submit a manual GL entry for maker-checker approval.

        Returns (approval_request.id, reference); without a ``reference`` the
        system assigns the next journal number (JV-YYYYMM-000001). The journal entry is NOT posted until
        the request is approved via ApprovalService.approve().
        """
        from app.modules.maker_checker.service import ApprovalService

        # Validate balance before submitting (fail fast before creating an approval row)
        total_debit = sum(Decimal(str(ln["debit_amount"])) for ln in lines)
        total_credit = sum(Decimal(str(ln["credit_amount"])) for ln in lines)
        if total_debit != total_credit:
            raise ValueError(
                f"Journal entry is not balanced: debits={total_debit}, credits={total_credit}"
            )
        if len(lines) < 2:
            raise ValueError("Journal entry must have at least 2 lines")

        if reference is None:
            seq = await self._session.scalar(
                text("SELECT nextval('manual_journal_number_seq')")
            )
            reference = f"JV-{datetime.now(UTC):%Y%m}-{seq:06d}"

        payload = {
            "reference": reference,
            "description": description,
            "posted_by": str(submitted_by),
            "idempotency_key": idempotency_key,
            "lines": [
                {
                    "account_id": str(ln["account_id"]),
                    "debit_amount": str(ln["debit_amount"]),
                    "credit_amount": str(ln["credit_amount"]),
                    "description": ln.get("description"),
                    "sub_ledger_type": ln.get("sub_ledger_type"),
                    "sub_ledger_id": (
                        str(ln["sub_ledger_id"])
                        if ln.get("sub_ledger_id") is not None
                        else None
                    ),
                }
                for ln in lines
            ],
        }

        approval_svc = ApprovalService(self._session)
        request = await approval_svc.submit(
            operation_type="ledger.post_journal_entry",
            payload=payload,
            requested_by=submitted_by,
        )
        return request.id, reference

    async def get_debit_line(self, entry_id: uuid.UUID) -> JournalLine:
        """The debit side of an entry that has exactly one debit line.

        Lets other modules check a repeated request against what was posted.
        """
        return (
            await self._session.scalars(
                select(JournalLine).where(
                    JournalLine.journal_entry_id == entry_id,
                    JournalLine.debit_amount > 0,
                )
            )
        ).one()

    async def get_account_balance(self, account_id: uuid.UUID) -> Decimal:
        """Derive balance from journal_lines. Never stored — computed on demand.

        Normal balance convention:
          ASSET / EXPENSE   → debit-normal  → balance = SUM(debit) - SUM(credit)
          LIABILITY / EQUITY / INCOME → credit-normal → balance = SUM(credit) - SUM(debit)
        """
        account = await self.get_account(account_id)

        row = await self._session.execute(
            select(
                func.coalesce(func.sum(JournalLine.debit_amount), Decimal("0")).label("total_debit"),
                func.coalesce(func.sum(JournalLine.credit_amount), Decimal("0")).label("total_credit"),
            ).where(JournalLine.account_id == account_id)
        )
        r = row.one()
        total_debit: Decimal = r.total_debit
        total_credit: Decimal = r.total_credit

        if account.account_type in _DEBIT_NORMAL:
            return total_debit - total_credit
        return total_credit - total_debit
