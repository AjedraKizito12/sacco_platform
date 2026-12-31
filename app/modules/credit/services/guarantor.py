# app/modules/credit/services/guarantor.py
"""GuarantorService — guarantor lifecycle + savings lien management."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.credit.schemas import GuarantorCheckOut

from app.modules.credit.models import (
    LoanApplication,
    LoanGuarantor,
    LoanGuarantorLien,
    LoanProduct,
)
from app.modules.maker_checker.registry import ExecutionBlocked

_log = structlog.get_logger(__name__)

_CENT = Decimal("0.01")
_ACTIVE = ("nominated", "accepted")


class GuarantorsNotReady(ExecutionBlocked):
    """The loan can't go ahead yet. The message names guarantors: staff only."""


@dataclass
class GuarantorCover:
    """One guarantor's share of a loan and whether they can answer for it."""

    guarantor: LoanGuarantor
    name: str
    share: Decimal
    savings_account_id: uuid.UUID | None
    covered: bool
    # What is missing, in words for staff. None when nothing is.
    problem: str | None


@dataclass
class GuarantorCheck:
    required: int
    covers: list[GuarantorCover]
    # Why the loan can't be approved or paid out. None when it can.
    reason: str | None


def split_shares(total: Decimal, count: int) -> list[Decimal]:
    """Split ``total`` into ``count`` shares that add up to it exactly."""
    base = (total / count).quantize(_CENT, rounding=ROUND_DOWN)
    left = total - base * count
    shares = []
    for _ in range(count):
        extra = min(left, _CENT)
        shares.append(base + extra)
        left -= extra
    return shares


def _people(count: int) -> str:
    return f"{count} guarantor{'' if count == 1 else 's'}"


class GuarantorService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _product(self, application: LoanApplication) -> LoanProduct:
        product = await self._session.get(LoanProduct, application.loan_product_id)
        if product is None:
            raise ValueError(f"LoanProduct '{application.loan_product_id}' not found")
        return product

    async def list_for_application(self, application_id: uuid.UUID) -> list[LoanGuarantor]:
        """Everybody ever nominated, declined ones included, oldest first."""
        result = await self._session.execute(
            select(LoanGuarantor)
            .where(LoanGuarantor.loan_application_id == application_id)
            .order_by(LoanGuarantor.created_at, LoanGuarantor.id)
        )
        return list(result.scalars().all())

    # ── The rule ──────────────────────────────────────────────────────────────

    async def _cover(
        self, guarantor: LoanGuarantor, borrower_id: uuid.UUID, share: Decimal
    ) -> GuarantorCover:
        """Compare a share with the savings the lien would be placed on."""
        from app.modules.members.service import MemberService
        from app.modules.savings.service import SavingsService

        member = await MemberService(self._session).get_member(guarantor.guarantor_member_id)
        savings_svc = SavingsService(self._session)
        account = await savings_svc.get_primary_account_for_member(member.id)
        free = (
            await savings_svc.get_available_balance(account.id) if account else Decimal("0")
        )
        problem = None
        if member.id == borrower_id:
            problem = f"{member.full_name} is the borrower"
        elif member.status != "active":
            problem = f"{member.full_name} is not an active member"
        elif account is None:
            problem = f"{member.full_name} has no savings account"
        elif free < share:
            problem = (
                f"{member.full_name} has {free:,.2f} free in savings "
                f"and must cover {share:,.2f}"
            )
        return GuarantorCover(
            guarantor=guarantor,
            name=member.full_name,
            share=share,
            savings_account_id=account.id if account else None,
            covered=account is not None and free >= share,
            problem=problem,
        )

    async def check(
        self, application: LoanApplication, principal: Decimal, *, lock: bool = False
    ) -> GuarantorCheck:
        """The one rule for approving and paying out a loan.

        A product that requires N guarantors needs exactly N who accepted, are
        active members and have free savings for their share of ``principal``.
        ``lock=True`` holds those savings until the transaction ends.
        """
        from app.modules.savings.service import SavingsService

        required = (await self._product(application)).required_guarantors
        if required == 0:
            return GuarantorCheck(required=0, covers=[], reason=None)

        active = [
            g for g in await self.list_for_application(application.id) if g.status in _ACTIVE
        ]
        if lock:
            savings_svc = SavingsService(self._session)
            accounts = [
                await savings_svc.get_primary_account_for_member(g.guarantor_member_id)
                for g in active
            ]
            await savings_svc.lock_accounts([a.id for a in accounts if a is not None])

        # Each keeps the share they agreed to, unless those no longer add up to
        # the principal.
        shares = [g.guaranteed_amount for g in active]
        if len(active) == required and sum(shares) != principal:
            shares = split_shares(principal, required)
        covers = [
            await self._cover(g, application.member_id, share)
            for g, share in zip(active, shares, strict=True)
        ]

        problems = []
        if len(active) != required:
            problems.append(
                f"This loan needs {_people(required)} and has {len(active)} nominated"
            )
        for cover in covers:
            if cover.guarantor.status != "accepted":
                problems.append(f"{cover.name} has not accepted yet")
            if cover.problem:
                problems.append(cover.problem)
        return GuarantorCheck(
            required=required, covers=covers, reason=". ".join(problems) or None
        )

    async def require_ready(
        self, application: LoanApplication, principal: Decimal, *, lock: bool = False
    ) -> list[GuarantorCover]:
        """Raise GuarantorsNotReady unless ``check`` passes; return the covers."""
        result = await self.check(application, principal, lock=lock)
        if result.reason:
            raise GuarantorsNotReady(result.reason)
        return result.covers

    async def overview(self, application: LoanApplication) -> GuarantorCheckOut:
        """Every guarantor of an application, as staff see them."""
        from app.modules.credit.schemas import GuarantorCheckOut, GuarantorDetailOut
        from app.modules.members.service import MemberService

        undecided = application.status in ("submitted", "under_review", "approved")
        result = GuarantorCheck(
            required=(await self._product(application)).required_guarantors,
            covers=[],
            reason=None,
        )
        if undecided:
            principal = application.approved_amount or application.requested_amount
            result = await self.check(application, principal)
        covers = {c.guarantor.id: c for c in result.covers}

        member_svc = MemberService(self._session)
        guarantors = []
        for g in await self.list_for_application(application.id):
            member = await member_svc.get_member(g.guarantor_member_id)
            cover = covers.get(g.id)
            guarantors.append(
                GuarantorDetailOut(
                    id=g.id,
                    loan_application_id=g.loan_application_id,
                    guarantor_member_id=g.guarantor_member_id,
                    guaranteed_amount=cover.share if cover else g.guaranteed_amount,
                    status=g.status,
                    consented_at=g.consented_at,
                    name=member.full_name,
                    member_number=member.member_number,
                    covered=cover.covered if cover else None,
                    problem=cover.problem if cover else None,
                )
            )
        return GuarantorCheckOut(
            required=result.required,
            open_places=max(result.required - len(covers), 0) if undecided else 0,
            reason=result.reason,
            guarantors=guarantors,
        )

    # ── Nomination ────────────────────────────────────────────────────────────

    async def nominate(
        self,
        *,
        application_id: uuid.UUID,
        guarantor_member_ids: list[uuid.UUID],
        actor_id: uuid.UUID,
    ) -> list[LoanGuarantor]:
        """Fill every open guarantor place on an undecided application.

        A declined guarantor leaves their place open for somebody else. Their row
        stays as history, so the same member can't be nominated twice.
        """
        from app.modules.members.service import MemberService

        # Locked, so that two people can't fill the same place.
        application = await self._session.scalar(
            select(LoanApplication)
            .where(LoanApplication.id == application_id)
            .with_for_update()
        )
        if application is None:
            raise ValueError(f"LoanApplication '{application_id}' not found")
        if application.status not in ("submitted", "under_review"):
            raise ValueError(
                f"Guarantors can't be added: the application is already {application.status}"
            )

        product = await self._product(application)
        required = product.required_guarantors
        if required == 0:
            raise ValueError(
                f"Loan product '{product.name}' does not require guarantors"
            )
        existing = {
            g.guarantor_member_id: g for g in await self.list_for_application(application_id)
        }
        active = [g for g in existing.values() if g.status in _ACTIVE]
        places = required - len(active)
        if places <= 0:
            raise ValueError(f"This loan already has its {_people(required)}")
        if len(guarantor_member_ids) != places:
            raise ValueError(
                f"Product requires {_people(required)}; {places} still to nominate, "
                f"got {len(guarantor_member_ids)}"
            )
        if len(set(guarantor_member_ids)) != len(guarantor_member_ids):
            raise ValueError("Duplicate guarantor member IDs")
        if application.member_id in guarantor_member_ids:
            raise ValueError("Borrower cannot be their own guarantor")

        member_svc = MemberService(self._session)
        for member_id in guarantor_member_ids:
            member = await member_svc.get_member(member_id)
            if member.status != "active":
                raise ValueError(f"{member.full_name} is not an active member")
            if member_id in existing:
                raise ValueError(
                    f"{member.full_name} already {existing[member_id].status} "
                    "on this application"
                )

        # The shares nobody holds yet.
        shares = split_shares(application.requested_amount, required)
        for g in active:
            if g.guaranteed_amount in shares:
                shares.remove(g.guaranteed_amount)

        guarantors: list[LoanGuarantor] = []
        for member_id, share in zip(guarantor_member_ids, shares, strict=False):
            lg = LoanGuarantor(
                loan_application_id=application_id,
                guarantor_member_id=member_id,
                guaranteed_amount=share,
                status="nominated",
                idempotency_key=f"guarantee-{application_id}-{member_id}",
            )
            self._session.add(lg)
            guarantors.append(lg)

        await self._session.flush()
        _log.info(
            "credit.guarantors.nominated",
            application_id=str(application_id),
            count=len(guarantors),
        )
        return guarantors

    # ── Consent ───────────────────────────────────────────────────────────────

    async def accept(
        self,
        *,
        loan_guarantor_id: uuid.UUID,
        guarantor_member_id: uuid.UUID,
    ) -> LoanGuarantor:
        """Guarantor accepts nomination. actor must be the nominated guarantor."""
        lg = await self._session.get(LoanGuarantor, loan_guarantor_id)
        if lg is None:
            raise ValueError(f"LoanGuarantor '{loan_guarantor_id}' not found")
        if lg.guarantor_member_id != guarantor_member_id:
            raise ValueError(
                f"Member '{guarantor_member_id}' is not authorised to accept this guarantee"
            )
        if lg.status != "nominated":
            raise ValueError(f"Cannot accept guarantor with status '{lg.status}'")

        # An early warning. Savings can still leave, so the payout checks again.
        application = await self._session.get_one(LoanApplication, lg.loan_application_id)
        cover = await self._cover(lg, application.member_id, lg.guaranteed_amount)
        if cover.problem:
            raise ValueError(cover.problem)

        lg.status = "accepted"
        lg.consented_at = datetime.now(UTC)
        await self._session.flush()
        _log.info("credit.guarantor.accepted", loan_guarantor_id=str(loan_guarantor_id))
        return lg

    async def decline(
        self,
        *,
        loan_guarantor_id: uuid.UUID,
        guarantor_member_id: uuid.UUID,
    ) -> LoanGuarantor:
        """Guarantor declines nomination."""
        lg = await self._session.get(LoanGuarantor, loan_guarantor_id)
        if lg is None:
            raise ValueError(f"LoanGuarantor '{loan_guarantor_id}' not found")
        if lg.guarantor_member_id != guarantor_member_id:
            raise ValueError(
                f"Member '{guarantor_member_id}' is not authorised to decline this guarantee"
            )
        if lg.status != "nominated":
            raise ValueError(f"Cannot decline guarantor with status '{lg.status}'")

        lg.status = "declined"
        await self._session.flush()
        _log.info("credit.guarantor.declined", loan_guarantor_id=str(loan_guarantor_id))
        return lg

    # ── Lien lifecycle (called by disbursement/repayment/write-off) ───────────

    async def place_liens(self, *, loan_id: uuid.UUID, covers: list[GuarantorCover]) -> None:
        """Pledge the savings that ``require_ready(lock=True)`` checked and locked
        earlier in this transaction."""
        if not covers:
            return
        for cover in covers:
            cover.guarantor.loan_id = loan_id
            cover.guarantor.guaranteed_amount = cover.share
            self._session.add(
                LoanGuarantorLien(
                    loan_guarantor_id=cover.guarantor.id,
                    savings_account_id=cover.savings_account_id,
                    original_lien=cover.share,
                    current_lien=cover.share,
                    is_active=True,
                )
            )

        await self._session.flush()
        _log.info("credit.guarantor_liens.placed", loan_id=str(loan_id), count=len(covers))

    async def adjust_liens(
        self,
        *,
        loan_id: uuid.UUID,
        principal_applied: Decimal,
        original_principal: Decimal,
    ) -> None:
        """Proportionally reduce liens after a repayment."""
        if principal_applied <= Decimal("0") or original_principal <= Decimal("0"):
            return

        result = await self._session.execute(
            select(LoanGuarantorLien)
            .join(LoanGuarantor, LoanGuarantorLien.loan_guarantor_id == LoanGuarantor.id)
            .where(LoanGuarantor.loan_id == loan_id)
            .where(LoanGuarantorLien.is_active.is_(True))
        )
        liens = list(result.scalars().all())
        if not liens:
            return

        fraction = principal_applied / original_principal
        for lien in liens:
            reduction = lien.original_lien * fraction
            lien.current_lien = max(Decimal("0"), lien.current_lien - reduction)

        await self._session.flush()

    async def release_liens(self, *, loan_id: uuid.UUID) -> None:
        """Release all liens on loan closure or write-off."""
        result = await self._session.execute(
            select(LoanGuarantorLien)
            .join(LoanGuarantor, LoanGuarantorLien.loan_guarantor_id == LoanGuarantor.id)
            .where(LoanGuarantor.loan_id == loan_id)
            .where(LoanGuarantorLien.is_active.is_(True))
        )
        liens = list(result.scalars().all())
        for lien in liens:
            lien.is_active = False
            lien.current_lien = Decimal("0")

        result2 = await self._session.execute(
            select(LoanGuarantor)
            .where(LoanGuarantor.loan_id == loan_id)
            .where(LoanGuarantor.status == "accepted")
        )
        for g in result2.scalars().all():
            g.status = "released"
            g.released_at = datetime.now(UTC)

        await self._session.flush()
        _log.info("credit.guarantor_liens.released", loan_id=str(loan_id))

    async def reactivate_liens(
        self,
        *,
        loan_id: uuid.UUID,
        restored_amount: Decimal,
    ) -> None:
        """Reactivate liens after write-off recovery."""
        result = await self._session.execute(
            select(LoanGuarantor)
            .where(LoanGuarantor.loan_id == loan_id)
            .where(LoanGuarantor.status == "released")
        )
        guarantors = list(result.scalars().all())
        if not guarantors:
            return

        lien_share = restored_amount / Decimal(str(len(guarantors)))

        for g in guarantors:
            g.status = "accepted"
            g.released_at = None

            result2 = await self._session.execute(
                select(LoanGuarantorLien)
                .where(LoanGuarantorLien.loan_guarantor_id == g.id)
                .where(LoanGuarantorLien.is_active.is_(False))
                .order_by(LoanGuarantorLien.created_at.desc())
                .limit(1)
            )
            lien = result2.scalar_one_or_none()
            if lien is not None:
                lien.current_lien = lien_share
                lien.is_active = True

        await self._session.flush()
        _log.info("credit.guarantor_liens.reactivated", loan_id=str(loan_id))
