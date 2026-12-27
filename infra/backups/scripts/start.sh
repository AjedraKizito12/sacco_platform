#!/usr/bin/env bash
# Sidecar entrypoint: make sure the pgBackRest stanza exists, then hand over to
# supercronic. Postgres archives WAL continuously, so a missing stanza (a fresh
# or wiped repo) must be fixed at boot, not at the next nightly backup.
# Never fatal: if Postgres or the repo is not ready yet, the nightly backup.sh
# retries ensure_stanza before every backup anyway.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$DIR/lib.sh"
set +e

for attempt in 1 2 3 4 5; do
  if ensure_stanza; then
    echo "start: pgBackRest stanza ready"
    break
  fi
  echo "start: ensure_stanza failed (attempt ${attempt}/5); retrying in 10s" >&2
  sleep 10
done

exec /usr/local/bin/supercronic /opt/backups/crontab
