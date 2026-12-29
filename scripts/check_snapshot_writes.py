"""CI check: loan snapshot columns are only written inside app/modules/credit/services/.

Usage: python scripts/check_snapshot_writes.py [directory ...]   (default: app)
Exit 0 = clean, 1 = violation found, 2 = nothing was checked or a file did not parse.

Reads (schemas, reports, comments) are fine. These count as writes:
  - loan.accrued_interest = ...   (also +=, tuple targets and setattr)
  - Loan(accrued_interest=...) and .values(accrued_interest=...) / .values({...})
  - raw SQL: UPDATE/ON CONFLICT ... SET accrued_interest = ..., INSERT INTO loans (...)

It parses the code instead of searching text, so it needs no ripgrep.
"""
from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

SNAPSHOT_COLS = (
    "outstanding_principal",
    "accrued_interest",
    "accrued_penalties",
    "total_paid_principal",
    "total_paid_interest",
    "total_paid_penalties",
    "total_written_off",
)
ALLOWED_DIR = "app/modules/credit/services/"
# Demo data: inserts a ready-made sample loan, never touches an existing one.
ALLOWED_FILES = frozenset({"app/platform_/seeds/smoke.py"})

_COLS = "|".join(SNAPSHOT_COLS)
# A SET clause ends at WHERE, so filters are not mistaken for writes.
_SQL_SET = re.compile(r"\bSET\b(?:(?!\bWHERE\b).)*", re.I | re.S)
_SQL_SET_COL = re.compile(rf"\b({_COLS})\b\"?\s*=(?!=)", re.I)
_SQL_INSERT = re.compile(r"\bINSERT\s+INTO\s+\S*\bloans\b.*", re.I | re.S)
_SQL_INSERT_COL = re.compile(rf"\b({_COLS})\b", re.I)


def _sql_text(node: ast.AST) -> str | None:
    """The text of a string expression; interpolated parts become a placeholder."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_sql_text(part) or "x" for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _sql_text(node.left), _sql_text(node.right)
        if left is None and right is None:
            return None
        return (left or "x") + (right or "x")
    return None


def _targets(node: ast.expr) -> Iterator[ast.expr]:
    if isinstance(node, ast.Tuple | ast.List):
        for item in node.elts:
            yield from _targets(item)
    elif isinstance(node, ast.Starred):
        yield from _targets(node.value)
    else:
        yield node


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _column(key: ast.expr | None) -> str | None:
    """Column named by a dict key: "accrued_interest" or Loan.accrued_interest."""
    if isinstance(key, ast.Constant):
        return str(key.value)
    return key.attr if isinstance(key, ast.Attribute) else None


def _writes(node: ast.AST) -> Iterator[str]:
    if isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
        for raw in node.targets if isinstance(node, ast.Assign) else [node.target]:
            for target in _targets(raw):
                if isinstance(target, ast.Attribute) and target.attr in SNAPSHOT_COLS:
                    yield target.attr
    elif isinstance(node, ast.Call):
        name = _call_name(node)
        if name == "setattr" and len(node.args) > 1:
            column = _column(node.args[1])
            if column in SNAPSHOT_COLS:
                yield str(column)
        if name in ("Loan", "values"):
            columns = [kw.arg for kw in node.keywords]
            for arg in [*node.args, *(kw.value for kw in node.keywords if kw.arg is None)]:
                if isinstance(arg, ast.Dict):
                    columns += [_column(key) for key in arg.keys]
            yield from (c for c in columns if c in SNAPSHOT_COLS)


def _docstrings(tree: ast.AST) -> set[int]:
    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }


def find_writes(source: str, filename: str = "<string>") -> list[tuple[int, str]]:
    """(line, column) of every snapshot-column write in the source."""
    tree = ast.parse(source, filename)
    docstrings = _docstrings(tree)
    found: set[tuple[int, str]] = set()
    inner: set[int] = set()  # parts of a string that was already checked whole
    for node in ast.walk(tree):  # breadth-first, so outer expressions come first
        found.update((getattr(node, "lineno", 0), column) for column in _writes(node))
        if id(node) in docstrings or id(node) in inner:
            continue
        sql = _sql_text(node)
        if sql is not None:
            inner.update(id(child) for child in ast.walk(node))
            for clause, column_in in ((_SQL_SET, _SQL_SET_COL), (_SQL_INSERT, _SQL_INSERT_COL)):
                for match in clause.finditer(sql):
                    columns = column_in.findall(match.group())
                    found.update((getattr(node, "lineno", 0), c.lower()) for c in columns)
    return sorted(found)


def main(argv: list[str]) -> int:
    checked = 0
    violations: list[str] = []
    for root in argv or ["app"]:
        for path in sorted(Path(root).rglob("*.py")):
            name = path.as_posix()
            if name.startswith(ALLOWED_DIR) or name in ALLOWED_FILES:
                continue
            checked += 1
            try:
                writes = find_writes(path.read_text(encoding="utf-8"), name)
            except SyntaxError as exc:
                print(f"ERROR: cannot parse {name}: {exc}")
                return 2
            violations += [f"{name}:{line}: writes {column}" for line, column in writes]

    if not checked:
        print("ERROR: no Python files found. Run this from the repository root.")
        return 2
    if violations:
        print(f"ERROR: loan snapshot columns written outside {ALLOWED_DIR}:")
        print("\n".join(violations))
        print("\nMove the write into a credit service. See CLAUDE.md 'Credit module contracts'.")
        return 1
    print(f"OK: {checked} files checked, no snapshot column writes outside {ALLOWED_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
