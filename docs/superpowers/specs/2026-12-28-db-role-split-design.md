# Database role split: owner vs. DML-only app role (launch-readiness C2)

**Status:** design, pending approval · **Date:** 2026-12-28

## Why

Tenant migration 021 installs triggers that reject UPDATE/DELETE/TRUNCATE on
the five money tables. Today every process (api, worker, beat, migrate)
connects as `sacco`, the cluster superuser that also owns every table. That
role can `ALTER TABLE … DISABLE TRIGGER` or `SET session_replication_role =
replica`, so any SQL running on the app's connection (a bug, an injection, a
hand-typed statement in an app shell) can switch the lock off. The lock only
holds if the running app's role can do neither: it must not be a superuser and
must not own the tables.

## Goals

- api, the general Celery worker and beat connect as **`sacco_app`**:
  `NOSUPERUSER NOCREATEDB NOCREATEROLE`, owns nothing, DML only.
- All schema objects (platform schema, every tenant schema, their tables,
  sequences, functions, triggers, `alembic_version` tables) are owned by
  **`sacco_owner`**: `NOSUPERUSER`, `CREATE` on the database (to create tenant
  schemas). It is used only by migrations and tenant provisioning.
- `sacco` stays the cluster superuser, used only for bootstrap (role setup) and
  infra that already uses it (pgBackRest, backup telemetry, offboarding
  archival `DROP SCHEMA`). No app process holds its password.
- `sacco_app` cannot disable the ledger lock: proven by a test.

## Non-goals

- Splitting infra roles (backup sidecar, archival pipeline) off the superuser.
- Running the whole pytest suite as `sacco_app` (fixtures do DDL and the
  ledger-cleanup bypass needs superuser). One focused test covers the boundary.
- A secrets vault (separate open item A4).

## Anti-goals

- Making `sacco_app` a member of `sacco_owner` (it could `SET ROLE` and disable
  the triggers — the whole point is lost).
- Any app code path that holds owner credentials outside the provisioner.
- Granting `sacco_app` `CREATE` on any schema.

## Approaches considered

1. **Dedicated provisioning worker (chosen by Liam).** A new `provisioner`
   container consumes only a `provisioning` Celery queue and is the only
   long-running process with owner credentials. Costs one container per
   compose file.
2. **Existing worker holds both URLs.** Provisioning code uses a second
   `MIGRATION_DATABASE_URL`. No new container, but every worker task runs in a
   process with owner rights. Rejected.
3. **Provisioning DDL outside the app** (operator script after POST). Breaks the
   async 202/poll provisioning contract. Rejected.

## Design

### Roles and privileges

Role setup is `scripts/setup_db_roles.py` (psycopg2, idempotent), run as the
superuser. It:

1. Creates `sacco_owner` / `sacco_app` if missing (LOGIN, the attributes above)
   and sets their passwords from `DB_OWNER_PASSWORD` / `DB_APP_PASSWORD`
   (re-running rotates the password to the env value).
2. `GRANT CONNECT, CREATE ON DATABASE <db> TO sacco_owner`;
   `GRANT CONNECT ON DATABASE <db> TO sacco_app`.
3. Transfers ownership of the `platform` schema and every `tenant_*` schema in
   `pg_namespace`, plus every table, sequence, view and function in them, to
   `sacco_owner` (explicit `ALTER … OWNER TO`, not `REASSIGN OWNED BY sacco`,
   which would also move database- and cluster-level objects). Triggers follow
   their table.
4. Grants on what exists: `USAGE` on those schemas; `SELECT, INSERT, UPDATE,
   DELETE` on all tables; `USAGE, SELECT, UPDATE` on all sequences — to
   `sacco_app`.
5. Default privileges so future objects need no per-object grant:
   `ALTER DEFAULT PRIVILEGES FOR ROLE sacco_owner GRANT USAGE ON SCHEMAS`,
   `… GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES`,
   `… GRANT USAGE, SELECT, UPDATE ON SEQUENCES` — all `TO sacco_app`. These are
   database-wide (no `IN SCHEMA`), so tenant schemas created later by the
   provisioner are covered automatically.
6. Revokes `UPDATE, DELETE, TRUNCATE` on the five money tables in every tenant
   schema from `sacco_app` — a second lock independent of the triggers.
   *(Claude's call: cheap defense in depth; the triggers already reject these,
   so no legitimate app path loses anything.)*

New tenants get the step-6 revoke from **tenant migration 022**, which revokes
on the five tables from `sacco_app` when that role exists (a `DO` block checking
`pg_roles`, so test and fresh databases without the role still migrate). The
table list is frozen in the migration, like 021.

### The one runtime DDL path in app code

`InvoiceService._next_invoice_number` runs `CREATE SEQUENCE IF NOT EXISTS
platform.invoice_seq_YYYY` on the first invoice of each year; `sacco_app` cannot
create objects. **Platform migration 017** adds
`platform.next_invoice_seq_value(year int) RETURNS bigint`, `SECURITY DEFINER`,
owned by `sacco_owner`, `SET search_path = pg_catalog, platform`: it creates the
year's sequence if missing and returns `nextval`. The service calls it instead.
Sequence names and the `INV-YYYY-NNNNNN` format are unchanged, so existing
yearly sequences keep counting. The function validates the year range (e.g.
2000–9999) before building the identifier.

Tenant provisioning (`CREATE SCHEMA`, tenant Alembic, seed, finalize) is the
other runtime DDL; it moves to the provisioner unchanged.

### Provisioner container and Celery routing

- `app/workers/celery_app.py`: `task_routes` sends
  `app.platform_.provisioning.tasks.provision_tenant` to queue `provisioning`.
- New `provisioner` service (both compose files): same image as the worker,
  `celery … worker -Q provisioning --concurrency=1`, same healthcheck style,
  `DATABASE_URL` = owner URL. Because provisioning code and both Alembic envs
  already read `DATABASE_URL`, **no provisioning code changes**.
- The general `worker` keeps its default queue (`celery`) and never consumes
  `provisioning`; if a provisioning task did reach it, `CREATE SCHEMA` would fail
  on permissions and the tenant would land in `failed` (retryable) — a loud,
  safe failure.

### Wiring credentials

- `.env.staging` gains `DB_OWNER_PASSWORD` and `DB_APP_PASSWORD`.
  `gen_staging_env.sh` generates them for new hosts. Existing hosts:
  `scripts/add_db_role_secrets.sh` appends whichever is missing (never
  overwrites). `deploy.sh` checks both are set before doing anything.
- Compose sets `DATABASE_URL` per service via `environment:` (which overrides
  `env_file`), built from those passwords: api/worker/beat → `sacco_app`;
  `migrate` and `provisioner` → `sacco_owner`. The existing `DATABASE_URL` line
  in `.env.staging` is no longer what the services use. A one-shot `db-roles`
  service (same image, superuser URL from `POSTGRES_PASSWORD`) runs
  `python -m scripts.setup_db_roles`.
- **Dev** (`docker-compose.yml`) mirrors this with fixed dev passwords, so a
  missing grant fails locally before staging (*Claude's call*). Host-side
  `make migrate` and the test database keep using `sacco`.

### Deploy order

`deploy.sh`: preflight (secrets present) → pull → build → `db-roles` →
platform migrate → tenant migrate → `up -d` (which starts `provisioner`).
Running `db-roles` every deploy is cheap, idempotent, and catches objects some
migration created as the wrong owner.

### Escape hatch

If staging breaks on a missing grant, pointing a service's `DATABASE_URL` back
at `sacco` restores the old behaviour immediately (superuser bypasses grants);
fix the grant and switch back.

## Testing

- `tests/security/test_db_roles.py` (against the test cluster, run as `sacco`):
  runs `setup_db_roles` with throwaway passwords on a scratch tenant schema that
  has the ledger lock installed, then connects as `sacco_app` and asserts:
  INSERT into a money table works; UPDATE/DELETE/TRUNCATE are refused; `ALTER
  TABLE … DISABLE TRIGGER` fails (not owner); `SET session_replication_role`
  fails; `CREATE TABLE` in the schema fails; ordinary DML on a non-money table
  works. Also asserts a schema/table created afterwards by `sacco_owner` is
  usable by `sacco_app` (default privileges). Cleans up roles and schema.
- `setup_db_roles` is run twice in the test to prove idempotency.
- Invoice numbering: existing tests keep passing through the new function, plus
  a test that a not-yet-existing year's sequence is created and starts at 1.
- Migration 022 upgrade/downgrade is a no-op when `sacco_app` is absent.
- Smoke on the dev stack: provision a tenant through the API and confirm the
  provisioner (not the worker) ran it, the schema is owned by `sacco_owner`, and
  the api serves it as `sacco_app`.

## Docs to update

`docs/security/launch-readiness-review.md` (tick C2), `threat-model.md`,
`secrets-management.md` (two new passwords, rotation = edit env + redeploy),
the staging guidebook/runbook (new service, deploy order, existing-host secret
step), CLAUDE.md infrastructure notes (provisioner + roles).

## Left to the builder

Exact SQL for the ownership loop (iterate `pg_class`/`pg_proc` per schema,
quote with `psycopg2.sql.Identifier`); healthcheck command for the provisioner;
how the test obtains connection URLs for the throwaway roles.
