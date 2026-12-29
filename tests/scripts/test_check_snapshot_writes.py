"""The CI guard for loan snapshot columns catches real writes and only those."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_snapshot_writes.py"

WRITES = {
    "assignment": "loan.accrued_interest = x\n",
    "augmented": "loan.accrued_interest += x\n",
    "tuple": "loan.status, loan.outstanding_principal = 'closed', 0\n",
    "setattr": "setattr(loan, 'total_written_off', x)\n",
    "constructor": "Loan(outstanding_principal=x)\n",
    "update_kwargs": "update(Loan).where(Loan.id == i).values(accrued_penalties=x)\n",
    "update_dict": "update(Loan).values({Loan.accrued_penalties: x})\n",
    "raw_sql": 'text("UPDATE loans SET accrued_penalties = 0 WHERE id = :i")\n',
    "raw_sql_second_column": 'text("UPDATE loans SET status = :s, total_paid_interest = :x")\n',
    "raw_sql_fstring": 'text(f"UPDATE {schema}.loans " "SET accrued_penalties = accrued_penalties + :a")\n',
    "raw_sql_concatenated": 'q = "UPDATE loans SET " + "status = 1, " + "accrued_interest = 0"\n',
    "raw_insert": 'text("INSERT INTO loans (id, outstanding_principal) VALUES (:i, :p)")\n',
}

READS = {
    "expression": "total = loan.accrued_interest + loan.outstanding_principal\n",
    "local_name": "accrued_interest = loan.accrued_interest\n",
    "schema_field": "class Out:\n    accrued_interest: int\n",
    "other_model": "PortfolioRow(outstanding_principal=loan.outstanding_principal)\n",
    "docstring": '"""Set loan.accrued_interest: SET accrued_interest = 0."""\n',
    "comment": "# loan.accrued_interest = 0\n",
    "comparison": "stmt = select(Loan).where(Loan.outstanding_principal == 0)\n",
    "select_sql": 'text("SELECT id FROM loans WHERE outstanding_principal = 0")\n',
    "filter_after_set": 'text("UPDATE loans SET status = :s WHERE outstanding_principal = 0")\n',
}


def _run(tmp_path: Path, source: str, name: str = "app/modules/fees/planted.py") -> subprocess.CompletedProcess[str]:
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source)
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "app"], cwd=tmp_path, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("source", WRITES.values(), ids=WRITES.keys())
def test_planted_write_is_caught(tmp_path: Path, source: str) -> None:
    result = _run(tmp_path, source)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "app/modules/fees/planted.py:1" in result.stdout


@pytest.mark.parametrize("source", READS.values(), ids=READS.keys())
def test_read_is_allowed(tmp_path: Path, source: str) -> None:
    result = _run(tmp_path, source)
    assert result.returncode == 0, result.stdout + result.stderr


def test_credit_services_may_write(tmp_path: Path) -> None:
    _run(tmp_path, "x = 1\n")  # something else to check, or the run counts as empty
    result = _run(tmp_path, "loan.accrued_interest = 0\n", "app/modules/credit/services/snapshot.py")
    assert result.returncode == 0, result.stdout


def test_checking_nothing_is_a_failure(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "app"], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert result.returncode == 2


def test_repository_is_clean() -> None:
    result = subprocess.run(  # noqa: S603
        ["bash", str(ROOT / "scripts" / "check_snapshot_writes.sh")],  # noqa: S607
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
