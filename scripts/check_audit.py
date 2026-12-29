"""CI gate: fail on any known vulnerability not listed in .github/audit-exceptions.json.

Usage: python scripts/check_audit.py {pip|pnpm} <report.json>

An exception names the package and the advisory ids, and says why it is
accepted. A new advisory for the same package still fails. So does an unreadable
report: a scan that did not run must not look like a clean one.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

EXCEPTIONS = Path(__file__).resolve().parents[1] / ".github" / "audit-exceptions.json"

# (package, version, advisory ids, fixed versions)
Finding = tuple[str, str, set[str], str]


def pip_findings(report: dict[str, Any]) -> list[Finding]:
    return [
        (
            dep["name"],
            dep["version"],
            {vuln["id"], *vuln.get("aliases", [])},
            ", ".join(vuln["fix_versions"]) or "no fix yet",
        )
        for dep in report["dependencies"]
        for vuln in dep.get("vulns", [])
    ]


def pnpm_findings(report: dict[str, Any]) -> list[Finding]:
    if "metadata" not in report:  # an error report has no counts
        raise KeyError("metadata")
    return [
        (
            item["module_name"],
            ", ".join(sorted({f["version"] for f in item["findings"]})),
            {item["github_advisory_id"], *item.get("cves", [])},
            item["patched_versions"],
        )
        for item in report["advisories"].values()
    ]


def main(ecosystem: str, report_path: str) -> int:
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
        findings = {"pip": pip_findings, "pnpm": pnpm_findings}[ecosystem](report)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"ERROR: the {ecosystem} audit produced no usable report ({exc!r})")
        return 2

    accepted: dict[tuple[str, str], bool] = {}
    for entry in json.loads(EXCEPTIONS.read_text(encoding="utf-8")):
        if not entry["reason"].strip():
            print(f"ERROR: the exception for {entry['package']} gives no reason")
            return 2
        if entry["ecosystem"] == ecosystem:
            accepted.update({(entry["package"], advisory): False for advisory in entry["ids"]})

    new = []
    for package, version, ids, fixed in findings:
        matches = [key for key in ((package, i) for i in ids) if key in accepted]
        accepted.update(dict.fromkeys(matches, True))
        if not matches:
            new.append(f"  {package} {version}: {', '.join(sorted(ids))} (fixed in: {fixed})")

    for (package, advisory), used in accepted.items():
        if not used:
            print(f"NOTE: the exception for {package} {advisory} is no longer needed; remove it")
    if new:
        print(f"ERROR: {len(new)} new known vulnerabilities:")
        print("\n".join(sorted(new)))
        print("Upgrade the package, or add an exception with a reason to .github/audit-exceptions.json")
        return 1
    print(f"OK: no new vulnerabilities ({len(findings)} accepted exceptions)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("pip", "pnpm"):
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
