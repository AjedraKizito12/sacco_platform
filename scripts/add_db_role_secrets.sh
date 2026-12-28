#!/usr/bin/env bash
# Add the DB role passwords to an existing .env.staging (hosts set up before
# the owner/app role split). Appends only keys that are missing; never
# overwrites. Usage: scripts/add_db_role_secrets.sh [env-file]
set -euo pipefail

cd "$(dirname "$0")/.."
OUT="${1:-.env.staging}"
[ -f "$OUT" ] || { echo "ERROR: $OUT not found." >&2; exit 1; }

added=0
for key in DB_OWNER_PASSWORD DB_APP_PASSWORD; do
  if ! grep -q "^${key}=" "$OUT"; then
    printf '%s=%s\n' "$key" "$(openssl rand -hex 24)" >> "$OUT"
    echo "Added $key"
    added=1
  fi
done
chmod 600 "$OUT"
[ "$added" = 1 ] || echo "Nothing to add: both keys already present in $OUT."
