#!/usr/bin/env bash
# CI check: credit module money boundaries (CLAUDE.md "Credit module contracts").
# Run: bash scripts/check_snapshot_writes.sh
# Exit 0 = clean, anything else = violation found or the check could not run.

set -euo pipefail
cd "$(dirname "$0")/.."

echo "Checking snapshot column writes are confined to app/modules/credit/services/ ..."
python3 scripts/check_snapshot_writes.py app

echo "Checking credit module does not call system_debit/system_credit ..."
# grep, not rg: it is on every runner. 0 = found, 1 = none, 2 = could not search.
status=0
grep -rnE "system_debit|system_credit" --include='*.py' app/modules/credit/ || status=$?
case $status in
  0)
    echo "ERROR: system_debit/system_credit used in the credit module."
    echo "Use SavingsService.record_external_credit / record_external_debit instead."
    exit 1
    ;;
  1) echo "OK: No system_debit/system_credit in credit module" ;;
  *) echo "ERROR: the search itself failed"; exit "$status" ;;
esac

echo "All checks passed."
