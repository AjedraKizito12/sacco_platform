"""Daily dependency-vulnerability scan beat (Phase 9).

    scan_dependencies   03:00 UTC — run pip-audit against the worker's own
                        Python environment, record one
                        platform.dependency_scan_results row.

Python only. npm/pnpm scanning runs in CI (security-scan.yml) and never writes
to dependency_scan_results.

A scanner failure (crash, timeout, missing binary, unparseable output) raises
ScanToolFailed and records NO row — a false "0 vulnerabilities" row is worse
than no data. Note pip-audit exits 1 whenever it FINDS vulnerabilities, so the
exit code alone does not signal failure: valid JSON output with exit 0 or 1 is
a successful scan.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.platform_.security.service import SecurityService
from app.workers.celery_app import celery_app

_log = structlog.get_logger(__name__)

_PIP_AUDIT_TIMEOUT_SECONDS = 600
_OK_EXIT_CODES = frozenset({0, 1})  # 0 = clean, 1 = vulnerabilities found


class ScanToolFailed(Exception):
    """pip-audit did not produce a usable result (distinct from a clean scan)."""


def _run_pip_audit() -> subprocess.CompletedProcess[str]:
    # Fixed argument list, no user input.
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pip_audit", "--format=json", "--progress-spinner=off"],
        capture_output=True,
        text=True,
        timeout=_PIP_AUDIT_TIMEOUT_SECONDS,
        check=False,
    )


async def _scan_python() -> dict[str, Any]:
    """Run pip-audit and flatten its JSON into {vulnerability_count, findings}."""
    try:
        proc = await asyncio.to_thread(_run_pip_audit)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ScanToolFailed(f"pip-audit could not run: {exc}") from exc

    if proc.returncode not in _OK_EXIT_CODES:
        raise ScanToolFailed(
            f"pip-audit exited {proc.returncode}: {proc.stderr.strip()[:500]}"
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ScanToolFailed(
            f"pip-audit output was not JSON (exit {proc.returncode}): "
            f"{proc.stderr.strip()[:500]}"
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("dependencies"), list):
        raise ScanToolFailed("pip-audit JSON missing 'dependencies' list")

    findings: list[dict[str, Any]] = []
    for dep in payload["dependencies"]:
        for vuln in dep.get("vulns") or []:
            findings.append(
                {
                    "package": dep.get("name"),
                    "installed_version": dep.get("version"),
                    "fix_versions": vuln.get("fix_versions") or [],
                    "advisory_id": vuln.get("id"),
                    "description": vuln.get("description") or "",
                }
            )
    return {"vulnerability_count": len(findings), "findings": findings}


async def _record(result: dict[str, Any]) -> None:
    """Persist one scan result in a platform session."""
    engine = create_async_engine(get_settings().database_url)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            await session.execute(text("SET LOCAL search_path TO platform"))
            session.sync_session.info["is_platform"] = True
            await SecurityService(session).record_scan(
                ecosystem="python",
                tool="pip-audit",
                vulnerability_count=result["vulnerability_count"],
                findings=result["findings"],
                scanned_at=datetime.now(UTC),
            )
            await session.commit()
    finally:
        await engine.dispose()


async def _run() -> dict[str, Any]:
    try:
        result = await _scan_python()
    except ScanToolFailed:
        _log.exception("security.scan_dependencies.tool_failed")
        return {"recorded": False}
    await _record(result)
    _log.info(
        "security.scan_dependencies.done",
        vulnerability_count=result["vulnerability_count"],
    )
    return {"recorded": True, "vulnerability_count": result["vulnerability_count"]}


@celery_app.task(name="app.platform_.security.beat.scan_dependencies")  # type: ignore[misc]
def scan_dependencies() -> dict[str, Any]:
    """Daily: pip-audit the runtime environment and record the result."""
    return asyncio.run(_run())
