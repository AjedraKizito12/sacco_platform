# Alert: WAL archiving failing

Definition: `infra/observability/logfire/alerts/wal-archive-failing.json`

- **Severity:** critical
- **Trigger condition:** `sacco_wal_archive_failing` reads 1 for every
  reading in a 5-minute window — Postgres's most recent WAL archive attempt
  failed and no segment has archived since.

## Why it matters

While this fires, WAL is not reaching the backup repository: point-in-time
recovery past the last archived segment is impossible, the next full backup
will fail its archive check, and unarchived WAL accumulates in `pg_wal` on
the database host (eventually filling the disk). This alert fires within
minutes; `backup-age` takes 36 hours.

## Likely causes

- **The pgBackRest stanza is missing** — the repository was wiped or
  recreated (locally: the `miniodata` volume was reset). Postgres logs show
  `FileMissingError: unable to open missing file '.../archive.info'`. The
  backup sidecar recreates the stanza at boot and before every backup
  (`infra/backups/scripts/start.sh`, `ensure_stanza`), so restarting it is
  usually enough.
- The object store is unreachable or rejecting requests (endpoint down,
  network, TLS, expired or rotated S3 credentials).
- The repository cipher passphrase changed (`PGBACKREST_REPO1_CIPHER_PASS`)
  and no longer matches the repo.
- The repository belongs to a different cluster (system-id mismatch after a
  cluster rebuild) — `stanza-create` refuses this deliberately.

## Response steps

1. Read the failure reason from the Postgres logs: the failing
   `archive-push` logs pgBackRest's error immediately above
   `archive command failed with exit code …`.
2. Confirm the state: `SELECT last_archived_wal, last_archived_time,
   failed_count, last_failed_time FROM pg_stat_archiver;`
3. Check the repo: `pgbackrest --stanza=sacco --config=/etc/pgbackrest/pgbackrest.conf info`
   (as the `postgres` OS user — locally `docker compose exec -T -u postgres postgres …`).
   `status: error (missing stanza path)` means the stanza is gone.
4. Missing stanza: restart the backup sidecar (locally `docker compose
   restart backup`) or run `stanza-create` by hand, then `check`.
   Other causes: fix the credential, endpoint or cipher, then run `check`.
5. Confirm recovery: `pgbackrest … check` archives a segment, and
   `pg_stat_archiver.last_archived_time` moves past `last_failed_time`. The
   gauge clears on the next beat tick.
6. If the repo was wiped, every earlier backup is gone with it: take a full
   backup now (`infra/backups/scripts/backup.sh`) and run the restore drill
   (`POST /platform/ops/backups/trigger-verification`) — see
   `docs/runbooks/backup-verification.md`.

## Escalation

- **P1** while it fires in production: there is no point-in-time recovery
  beyond the last archived segment. Page on-call; do not wait for the
  nightly backup to "fix itself" — it will fail too.
