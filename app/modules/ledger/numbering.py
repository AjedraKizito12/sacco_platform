"""System-generated chart-of-accounts codes. Pure: no DB, no I/O."""
from __future__ import annotations

from collections.abc import Collection, Iterator

_TYPE_BASE = {
    "asset": 1000,
    "liability": 2000,
    "equity": 3000,
    "income": 4000,
    "expense": 5000,
}


def _candidates(account_type: str, parent_code: str | None) -> Iterator[str]:
    if parent_code is not None:
        if parent_code.isdigit():
            # Sub-accounts sit just after their parent: 1000 -> 1010, 1020, ...
            parent = int(parent_code)
            for step, limit in ((10, 100), (1, 100)):
                for offset in range(step, limit, step):
                    yield str(parent + offset)
        for n in range(1, 10_000):
            yield f"{parent_code}-{n:02d}"
        return
    base = _TYPE_BASE[account_type]
    for step in (100, 10, 1):
        for offset in range(0, 1000, step):
            yield str(base + offset)
    for n in range(1, 10_000):
        yield f"{base}-{n:02d}"


def next_account_code(
    *, account_type: str, parent_code: str | None, taken: Collection[str]
) -> str:
    """The first free code in the type's thousand-block, or under the parent."""
    for code in _candidates(account_type, parent_code):
        if code not in taken:
            return code
    raise ValueError("No free account code is left for this account type")
