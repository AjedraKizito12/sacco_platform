"""scan_dependencies beat tests (Phase 9 Task 4). pip-audit is never shelled out."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import pytest

from app.platform_.security import beat
from app.platform_.security.beat import ScanToolFailed, _scan_python


@dataclass
class _FakeCompletedProcess:
    stdout: str
    returncode: int
    stderr: str = ""


_FIXTURE = json.dumps(
    {
        "dependencies": [
            {
                "name": "aiohttp",
                "version": "3.11.10",
                "vulns": [
                    {
                        "id": "PYSEC-2026-2097",
                        "fix_versions": ["3.13.4"],
                        "description": "...",
                    }
                ],
            },
            {"name": "fastapi", "version": "0.115.5", "vulns": []},
            # Packages pip-audit can't resolve carry a skip_reason and no vulns key.
            {"name": "sacco-platform", "skip_reason": "not on PyPI"},
        ]
    }
)


def _stub_run(monkeypatch: pytest.MonkeyPatch, proc: _FakeCompletedProcess) -> None:
    monkeypatch.setattr(beat.subprocess, "run", lambda *a, **k: proc)


def test_scan_dependencies_parses_pip_audit_output(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_run(monkeypatch, _FakeCompletedProcess(stdout=_FIXTURE, returncode=0))
    result = asyncio.run(_scan_python())
    assert result["vulnerability_count"] == 1
    finding = result["findings"][0]
    assert finding == {
        "package": "aiohttp",
        "installed_version": "3.11.10",
        "fix_versions": ["3.13.4"],
        "advisory_id": "PYSEC-2026-2097",
        "description": "...",
    }


def test_exit_code_1_with_findings_is_a_successful_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # pip-audit exits 1 whenever it FINDS vulnerabilities. That must be
    # recorded as findings, not treated as a scanner crash.
    _stub_run(monkeypatch, _FakeCompletedProcess(stdout=_FIXTURE, returncode=1))
    assert asyncio.run(_scan_python())["vulnerability_count"] == 1


def test_scan_dependencies_tool_failure_is_distinguishable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Review Focus: a crashed scanner must not look like "0 vulnerabilities found".
    _stub_run(
        monkeypatch,
        _FakeCompletedProcess(stdout="", returncode=1, stderr="network error"),
    )
    with pytest.raises(ScanToolFailed):
        asyncio.run(_scan_python())


@pytest.mark.parametrize(
    "stdout",
    ["not json", json.dumps({"unexpected": []}), json.dumps([1, 2])],
)
def test_unparseable_output_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, stdout: str
) -> None:
    _stub_run(monkeypatch, _FakeCompletedProcess(stdout=stdout, returncode=0))
    with pytest.raises(ScanToolFailed):
        asyncio.run(_scan_python())


def test_unexpected_exit_code_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_run(monkeypatch, _FakeCompletedProcess(stdout=_FIXTURE, returncode=2))
    with pytest.raises(ScanToolFailed):
        asyncio.run(_scan_python())


def test_missing_binary_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(*a: Any, **k: Any) -> Any:
        raise FileNotFoundError("pip-audit")

    monkeypatch.setattr(beat.subprocess, "run", _raise)
    with pytest.raises(ScanToolFailed):
        asyncio.run(_scan_python())


def test_task_does_not_record_a_row_when_scanner_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _boom() -> dict[str, Any]:
        raise ScanToolFailed("network error")

    recorded: list[dict[str, Any]] = []

    async def _record(result: dict[str, Any]) -> None:
        recorded.append(result)

    monkeypatch.setattr(beat, "_scan_python", _boom)
    monkeypatch.setattr(beat, "_record", _record)
    assert beat.scan_dependencies() == {"recorded": False}
    assert recorded == []


def test_task_records_a_row_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _ok() -> dict[str, Any]:
        return {"vulnerability_count": 0, "findings": []}

    recorded: list[dict[str, Any]] = []

    async def _record(result: dict[str, Any]) -> None:
        recorded.append(result)

    monkeypatch.setattr(beat, "_scan_python", _ok)
    monkeypatch.setattr(beat, "_record", _record)
    assert beat.scan_dependencies() == {"recorded": True, "vulnerability_count": 0}
    assert recorded == [{"vulnerability_count": 0, "findings": []}]
