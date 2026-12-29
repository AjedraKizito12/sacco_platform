#!/usr/bin/env bash
# CI check: RabbitMQ clients are imported only in app/core/outbox/.
# app/main.py is excluded: it uses aio_pika only for the /readyz health check.
# Uses grep, not rg: a runner without rg used to make this pass without checking.

set -euo pipefail
cd "$(dirname "$0")/.."

status=0
found=$(grep -rnE "^[[:space:]]*(import|from)[[:space:]]+(pika|aio_pika|kombu)\b" --include='*.py' app/ tests/) || status=$?
if [ "$status" -gt 1 ]; then
  echo "ERROR: the search itself failed"
  exit "$status"
fi
found=$(printf '%s' "$found" | grep -vE "^app/(core/outbox/|main\.py:)" || true)
if [ -n "$found" ]; then
  echo "$found"
  echo "ERROR: Direct RabbitMQ client import detected outside app/core/outbox/"
  exit 1
fi
echo "Outbox boundary check passed."
