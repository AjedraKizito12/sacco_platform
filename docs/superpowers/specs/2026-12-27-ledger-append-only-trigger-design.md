# Ledger append-only enforcement at the database level — design

Date: 2026-12-27 · Size: small change · Launch-readiness item C1
(`docs/security/launch-readiness-review.md`)

## Intent

CLAUDE.md rule 4 says financial rows are append-only (reversals are new
entries), but only application code enforces it. Make Postgres reject any
`UPDATE`, `DELETE` or `TRUNCATE` on the money tables, so a bug, a hand-run SQL
statement or a compromised app path cannot rewrite financial history.

## Goals

- Every tenant schema rejects `UPDATE` / `DELETE` / `TRUNCATE` on:
  `journal_entries`, `journal_lines`, `savings_transactions`,
  `share_transactions`, `loan_repayments`.
- The whole test suite runs with the lock on, so any hidden `UPDATE` (e.g. an
  ORM flush quirk) fails in tests, not in production.
- New tenants get it via provisioning (migrations to head); existing tenants
  via `scripts/migrate_all_tenants.py`.

## Non-goals

- No change to how reversals work (they already post new entries).
- Platform-schema billing tables (`invoices`, `payments`) are out of scope:
  they carry status transitions by design.
- No app-level bypass of any kind.

## Anti-goals

- A bypass flag the application could flip (custom GUC, role check in the
  trigger). That is the "admin override" CLAUDE.md forbids.

## Constraints

- Today no app code or script updates or deletes these tables (verified by
  grep). Seeds use `INSERT … ON CONFLICT DO NOTHING`, which fires no update
  trigger.
- Tests build the tenant schema with `Base.metadata.create_all`, not Alembic,
  and about 20 cleanup statements in 9 test files delete from these tables.
- `DROP SCHEMA` (offboarding archival), `pg_dump` / restore and the pgBackRest
  restore drill must keep working. None of them issue row-level `UPDATE` /
  `DELETE` on live rows, so they do.

## Approaches

- **A. Migration only** — trigger in tenant migration 021 plus one dedicated
  test. Smallest change, but the suite never runs with the lock, so a hidden
  `UPDATE` would first surface in production.
- **B. One definition used everywhere (chosen)** — the trigger SQL lives in one
  module, installed by the migration and by the test schema setup; test
  cleanups delete under Postgres's superuser-only
  `SET LOCAL session_replication_role = replica`. Costs test churn now; proves
  the codebase works with the lock on.
- **C. Trigger with a custom bypass setting** — least churn, but any app code
  could flip it. Rejected (anti-goal).

## Design (B)

- `app/modules/ledger/append_only.py`: `APPEND_ONLY_TABLES` (the five names)
  and functions returning the DDL — one shared plpgsql function
  `reject_append_only_mutation()` raising `insufficient_privilege`-class error
  with the table and operation in the message, plus per table a
  `BEFORE UPDATE OR DELETE … FOR EACH ROW` trigger and a
  `BEFORE TRUNCATE … FOR EACH STATEMENT` trigger. Install/uninstall are
  idempotent (`CREATE OR REPLACE FUNCTION`, `DROP TRIGGER IF EXISTS`). The
  function is created in the tenant schema (resolved by `search_path`, like
  every tenant object), never in `public`.
- `alembic/tenant/versions/021_ledger_append_only.py`: `upgrade()` runs the
  install DDL; `downgrade()` the uninstall DDL.
- `tests/conftest.py`: after `create_all`, install the same DDL in
  `tenant_test`. A `ledger_cleanup` helper (in a test utility module) runs
  deletes inside a transaction with `SET LOCAL session_replication_role =
  replica`; the 9 test files switch their cleanup deletes to it.
- Tests: for each table, `UPDATE`, `DELETE` and `TRUNCATE` are rejected and
  `INSERT` still works; the migration applies and downgrades cleanly on a
  throwaway tenant schema; a guard test fails if `app/` ever contains
  `session_replication_role`.
- Docs: CLAUDE.md rule 4 lists the real tables and notes DB enforcement; tick
  C1 in the launch-readiness review; threat-model note.
- Rollout: run migration 021 on the dev tenant; existing environments run
  `scripts/migrate_all_tenants.py` (staging on next deploy).

## Left to the builder

- Exact error message wording and SQLSTATE.
- Name and location of the test cleanup helper.
- Whether a cleanup site is better rewritten to avoid deleting at all (e.g.
  unique ids per test) rather than using the helper.
