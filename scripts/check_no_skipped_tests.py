"""CI check: fail when pytest skipped anything, or ran nothing.

Usage: python scripts/check_no_skipped_tests.py <junit.xml>

Some tests skip themselves when Elasticsearch or Redis is missing. In CI those
services are always there, so a skip means the check is not really running.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET  # noqa: S405 (our own pytest report)


def main(path: str) -> int:
    cases = list(ET.parse(path).iter("testcase"))  # noqa: S314
    skipped = [case for case in cases if case.find("skipped") is not None]
    for case in skipped:
        reason = case.find("skipped")
        message = reason.get("message", "") if reason is not None else ""
        print(f"SKIPPED {case.get('classname')}::{case.get('name')}: {message}")
    if not cases:
        print("ERROR: the report contains no tests")
        return 1
    if skipped:
        print(f"ERROR: {len(skipped)} of {len(cases)} tests were skipped")
        return 1
    print(f"OK: {len(cases)} tests ran, none skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
