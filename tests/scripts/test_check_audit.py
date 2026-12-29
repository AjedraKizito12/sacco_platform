"""The package audit gate blocks new findings and lets listed ones through."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts import check_audit


@pytest.fixture(autouse=True)
def _exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "exceptions.json"
    path.write_text(json.dumps([
        {"ecosystem": "pip", "package": "pillow", "ids": ["CVE-1"], "reason": "not used"},
        {"ecosystem": "pnpm", "package": "zod", "ids": ["GHSA-1"], "reason": "not reachable"},
    ]))
    monkeypatch.setattr(check_audit, "EXCEPTIONS", path)


def _pip(name: str, *ids: str) -> dict[str, Any]:
    vulns = [{"id": i, "aliases": [f"{i}-alias"], "fix_versions": []} for i in ids]
    return {"dependencies": [{"name": name, "version": "1", "vulns": vulns}]}


def _pnpm(name: str, advisory: str) -> dict[str, Any]:
    item = {
        "module_name": name, "findings": [{"version": "3"}],
        "github_advisory_id": advisory, "patched_versions": ">=4",
    }
    return {"advisories": {"1": item}, "metadata": {}}


@pytest.mark.parametrize(
    ("ecosystem", "report", "expected"),
    [
        ("pip", {"dependencies": [{"name": "a", "version": "1", "vulns": []}]}, 0),
        ("pip", _pip("pillow", "CVE-1"), 0),
        ("pip", _pip("pillow", "CVE-1", "CVE-2"), 1),  # a new one in a listed package
        ("pip", _pip("aiohttp", "CVE-1"), 1),  # the id is accepted for pillow only
        ("pnpm", _pnpm("zod", "GHSA-1"), 0),
        ("pnpm", _pnpm("zod", "GHSA-2"), 1),
        ("pnpm", {"error": {"code": "ERR_PNPM_AUDIT_BAD_RESPONSE"}}, 2),
        ("pip", {}, 2),
    ],
)
def test_gate(tmp_path: Path, ecosystem: str, report: dict[str, Any], expected: int) -> None:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    assert check_audit.main(ecosystem, str(path)) == expected


def test_empty_report_fails(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    path.write_text("")
    assert check_audit.main("pip", str(path)) == 2


def test_real_exceptions_all_have_a_reason() -> None:
    path = Path(__file__).resolve().parents[2] / ".github" / "audit-exceptions.json"
    for entry in json.loads(path.read_text()):
        assert entry["ids"] and len(entry["reason"]) > 30, entry["package"]
