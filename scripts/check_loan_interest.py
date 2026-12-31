#!/usr/bin/env python
"""List loans whose ledger says something else is owed than the loan does. Read only.

Before the flat-interest fix, a flat loan's whole interest was booked in the ledger at
payout but never added to what the borrower owes, so it was never collected and the
loan closed without it. This lists those loans, closed ones included, for every SACCO.

    docker exec -i <api container> python - < scripts/check_loan_interest.py

Uses DATABASE_URL, in a read-only transaction. Prints loan references and amounts,
no names. "missing" is what the ledger still expects minus what the loan says is owed.
"""
from __future__ import annotations

import asyncio
import os
import re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

# Penalties are left out: they are fees and sit on the fee accounts.
QUERY = """
WITH ledger AS (
    SELECT l.id, COALESCE(SUM(jl.debit_amount - jl.credit_amount), 0) AS receivable
    FROM loans l
    LEFT JOIN journal_lines jl ON jl.sub_ledger_type = 'loan' AND jl.sub_ledger_id = l.id
        AND jl.account_id IN (l.gl_principal_receivable_id, l.gl_interest_receivable_id)
    GROUP BY l.id
), schedule AS (
    SELECT loan_id, SUM(interest_due - interest_paid) AS unpaid
    FROM loan_installments WHERE NOT is_superseded GROUP BY loan_id
)
SELECT l.loan_reference, l.status, l.interest_method, l.principal_amount,
       l.outstanding_principal, l.accrued_interest, l.total_paid_interest,
       COALESCE(s.unpaid, 0) AS schedule_interest_unpaid,
       ledger.receivable - l.outstanding_principal - l.accrued_interest AS missing
FROM loans l JOIN ledger ON ledger.id = l.id LEFT JOIN schedule s ON s.loan_id = l.id
WHERE l.status <> 'disbursing'
ORDER BY l.loan_reference
"""


async def main() -> None:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            schemas = [
                s for s in await conn.scalars(
                    text("SELECT schema_name FROM platform.tenants ORDER BY schema_name")
                ) if re.fullmatch(r"[a-z_][a-z0-9_]*", s)
            ]
            for schema in schemas:
                if not await conn.scalar(text("SELECT to_regclass(:t)"), {"t": f"{schema}.loans"}):
                    print(f"{schema}: no loans table")
                    continue
                await conn.execute(text(f"SET LOCAL search_path TO {schema}, platform"))
                report(schema, (await conn.execute(text(QUERY))).mappings().all())
    finally:
        await engine.dispose()


def report(schema: str, loans: list) -> None:  # type: ignore[type-arg]
    methods: dict[str, int] = defaultdict(int)
    for loan in loans:
        methods[loan["interest_method"]] += 1
    wrong = [loan for loan in loans if loan["missing"] != 0]
    total = sum((loan["missing"] for loan in wrong), Decimal("0"))
    print(f"{schema}: {len(loans)} loans {dict(methods)}, {len(wrong)} differ, missing {total:,.2f}")
    for loan in wrong:
        print(
            f"  {loan['loan_reference']} {loan['interest_method']} {loan['status']}"
            f" principal {loan['principal_amount']:,.2f}"
            f" | loan says: principal {loan['outstanding_principal']:,.2f}"
            f" interest {loan['accrued_interest']:,.2f} (paid {loan['total_paid_interest']:,.2f})"
            f" | schedule interest unpaid {loan['schedule_interest_unpaid']:,.2f}"
            f" | missing {loan['missing']:,.2f}"
        )


if __name__ == "__main__":
    asyncio.run(main())
