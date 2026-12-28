# DB Role Split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The api, worker and beat connect as a non-superuser, non-owner, DML-only role (`sacco_app`), so the ledger append-only triggers cannot be disabled from the app's connection; all schema objects are owned by `sacco_owner`, used only by migrations and a dedicated provisioning worker.

**Architecture:** An idempotent `scripts/setup_db_roles.py` (run as the superuser on every deploy) creates the two roles, moves ownership of the `platform` + `tenant_*` schemas and their objects to `sacco_owner`, grants DML to `sacco_app`, sets database-wide default privileges, and revokes UPDATE/DELETE/TRUNCATE on the money tables. The one runtime DDL in app code (yearly invoice sequence) moves into a `SECURITY DEFINER` function. Tenant provisioning is routed to a `provisioning` Celery queue served only by a new `provisioner` container whose `DATABASE_URL` is the owner URL.

**Tech Stack:** PostgreSQL 16, psycopg2 (scripts), SQLAlchemy async, Alembic, Celery, Docker Compose, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-db-role-split-design.md`

## Global Constraints

- Role names: `sacco_owner` (owner), `sacco_app` (runtime). Superuser stays `sacco`.
- `sacco_owner`: `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`, `CONNECT, CREATE` on the database.
- `sacco_app`: `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`, `CONNECT` only, never a member of `sacco_owner`, never `CREATE` on any schema.
- `sacco_app` grants: `USAGE` on schemas; `SELECT, INSERT, UPDATE, DELETE` on tables; `USAGE, SELECT, UPDATE` on sequences. Default privileges `FOR ROLE sacco_owner` database-wide (no `IN SCHEMA`).
- Money tables (frozen list, same as migration 021): `journal_entries, journal_lines, savings_transactions, share_transactions, loan_repayments` — `sacco_app` loses `UPDATE, DELETE, TRUNCATE` on them.
- Secrets: `DB_OWNER_PASSWORD`, `DB_APP_PASSWORD` (generated `openssl rand -hex 24`). Never overwrite an existing value.
- All identifiers/passwords in role SQL go through `psycopg2.sql.Identifier` / `sql.Literal` — no f-string SQL with values.
- Scripts are invoked as modules: `python -m scripts.<name>` (the image's stub `app` package breaks `python scripts/x.py`).
- Invoice number format unchanged: sequence `platform.invoice_seq_YYYY`, number `INV-YYYY-NNNNNN`.
- Tests: `make test` / `make test-fast T=...` only (never bare pytest — it wipes the dev DB). ruff + mypy strict clean.

## Review Focus

1. **Sequences owned by a table column** (serial/identity) — `ALTER SEQUENCE … OWNER` errors on them ("linked to table"); they must be skipped because they follow their table. Task 1 test creates a `serial` column in the scratch schema.
2. **Enum/composite types and functions in the schemas** (e.g. `platform.check_approval_self_action`, `reject_append_only_mutation`) must change owner too, or a later owner-run migration that `ALTER`s them fails. Task 1 test asserts a function and an enum type in the scratch schema end up owned by the owner role.
3. **Re-running setup with a changed password** must rotate it, not fail on "role exists". Task 1 runs setup twice with different app passwords and logs in with the second.
4. **A provisioning task landing on the general worker** must fail loudly as `failed`, not half-provision. Task 4 test asserts the route; the permission failure is the backstop (documented, not tested).
5. **An object created by `sacco` after setup** (host-side `make migrate` in dev, a runbook restore of an archived tenant) is invisible to `sacco_app` until setup re-runs. Task 4 makes `make migrate` re-run setup; Task 5 documents re-running it after a manual restore.

---

### Task 1: Role setup script

**Files:**
- Create: `app/core/db_roles.py`
- Modify: `app/modules/ledger/append_only.py` (add one function)
- Create: `scripts/setup_db_roles.py`
- Test: `tests/security/test_db_roles.py`

**Interfaces:**
- Produces (`app/core/db_roles.py`): `OWNER_ROLE: Final = "sacco_owner"`, `APP_ROLE: Final = "sacco_app"`.
- Produces (`append_only.py`): `revoke_mutation_statements(role: str, tables: tuple[str, ...] = APPEND_ONLY_TABLES) -> list[str]` — one `REVOKE UPDATE, DELETE, TRUNCATE ON <table> FROM <role>` per table, unqualified (resolved via `search_path`, like `install_statements`); role validated against `^[a-z_][a-z0-9_]{0,62}$` (raise `ValueError`).
- Produces (`scripts/setup_db_roles.py`):
  `setup_db_roles(conn: psycopg2.extensions.connection, *, owner_role: str, app_role: str, owner_password: str, app_password: str, schemas: Sequence[str] | None = None) -> None` — `schemas=None` discovers `platform` + every `pg_namespace` matching `tenant\_%`. Runs in one transaction (commits at end).
  `main() -> None` — reads `DATABASE_URL` (superuser; asyncpg→psycopg2 swap like `migrate_all_tenants`), `DB_OWNER_PASSWORD`, `DB_APP_PASSWORD` (exit 1 with a clear message if missing), uses `OWNER_ROLE`/`APP_ROLE`.

- [ ] **Step 1: Write the failing test** `tests/security/test_db_roles.py`

Fixture (sync, psycopg2, superuser URL derived from `test_engine.url` as in `tests/platform_/test_migrate_all_tenants.py`): throwaway roles `t_owner_<hex6>` / `t_app_<hex6>`, scratch schema `tenant_roles_<hex6>` created by the superuser containing one money table, `journal_entries (id serial primary key, memo text)`, plus `notes (id serial primary key, body text)`, an enum type `status_t`, a function `f()`, and the ledger lock via `install_statements(("journal_entries",))` run with `search_path` set to the scratch schema. Teardown: `DROP SCHEMA … CASCADE`, then for each role `REASSIGN OWNED BY r TO CURRENT_USER; DROP OWNED BY r; DROP ROLE r`.

Tests (each calls `setup_db_roles(..., schemas=[scratch])`, then connects as the app role with `psycopg2.connect(url with user/password swapped)` and `SET search_path TO <scratch>`):
- `test_app_role_can_insert_but_not_rewrite_money_rows`: INSERT into `journal_entries` succeeds; `UPDATE`, `DELETE`, `TRUNCATE` each raise `psycopg2.errors.InsufficientPrivilege`.
- `test_app_role_cannot_disable_the_lock`: `ALTER TABLE journal_entries DISABLE TRIGGER ALL` raises `InsufficientPrivilege` (must be owner); `SET session_replication_role = replica` raises `InsufficientPrivilege`; `CREATE TABLE x (i int)` raises `InsufficientPrivilege`.
- `test_app_role_has_dml_on_ordinary_tables`: INSERT/UPDATE/DELETE on `notes` succeed (serial sequence usable).
- `test_objects_are_owned_by_owner_role`: schema, both tables, the `notes_id_seq`, `status_t` and `f()` owners (via `pg_namespace.nspowner`, `pg_class.relowner`, `pg_type.typowner`, `pg_proc.proowner`) all equal the owner role; app role `rolsuper` false and not a member of owner (`pg_has_role(app, owner, 'MEMBER')` false).
- `test_default_privileges_cover_objects_created_later`: connect as owner, `CREATE TABLE later (i int)` in the scratch schema and `CREATE SCHEMA tenant_later_<hex6>` with a table; app role can `INSERT` into both (drop the extra schema in teardown).
- `test_setup_is_idempotent_and_rotates_password`: run setup a second time with a different app password; app role logs in with the new one, and the old one raises `psycopg2.OperationalError`.

- [ ] **Step 2: Run to verify it fails**

Run: `make test-fast T=tests/security/test_db_roles.py`
Expected: collection error — `No module named 'scripts.setup_db_roles'`.

- [ ] **Step 3: Implement `db_roles.py`, `revoke_mutation_statements`, and `setup_db_roles`**

Order inside `setup_db_roles`: (1) create-or-alter each role (`CREATE ROLE` if absent in `pg_roles`, else `ALTER ROLE`) with the attributes in Global Constraints and `PASSWORD`; (2) database grants on `current_database()`; (3) per schema: `ALTER SCHEMA OWNER`; every `pg_class` row with relkind in `r, p, v, m, f` → `ALTER TABLE/VIEW/MATERIALIZED VIEW … OWNER`; relkind `S` → `ALTER SEQUENCE … OWNER` **only if** it has no `pg_depend` row with `deptype IN ('a','i')` on a table; `pg_proc` → `ALTER ROUTINE … OWNER` (signature via `oid::regprocedure`); `pg_type` with `typtype IN ('e','d','c')` and `typrelid = 0` (or relkind `c`) → `ALTER TYPE … OWNER`; (4) `GRANT USAGE ON SCHEMA`, `GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA`, `GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA` to app; (5) `ALTER DEFAULT PRIVILEGES FOR ROLE owner GRANT …` for SCHEMAS, TABLES, SEQUENCES to app; (6) for each schema that has the money tables, `SET LOCAL search_path` to it and run `revoke_mutation_statements(app_role, <those present>)`. Also `REVOKE CREATE ON SCHEMA public FROM PUBLIC` is NOT done (PG16 default already). Print one summary line per schema.

- [ ] **Step 4: Run to verify it passes**

Run: `make test-fast T=tests/security/test_db_roles.py` → all PASS. Then `ruff check app scripts tests && mypy app scripts/setup_db_roles.py` → clean.

- [ ] **Step 5: Commit**

```bash
git add app/core/db_roles.py app/modules/ledger/append_only.py scripts/setup_db_roles.py tests/security/test_db_roles.py
git commit -m "feat(db): idempotent owner/app role setup that keeps the ledger lock out of the app's reach"
```

### Task 2: Invoice sequence via SECURITY DEFINER function

**Files:**
- Create: `app/platform_/billing/invoice_sequence.py`
- Create: `alembic/platform/versions/017_invoice_seq_function.py` (revision `"017"`, down `"016"`)
- Modify: `app/platform_/billing/services/invoice_service.py:46-58` (`_next_invoice_number`)
- Modify: `tests/conftest.py` (install the function next to `install_statements()`)
- Test: `tests/platform_/billing/test_invoice_numbering.py`

**Interfaces:**
- Produces: `CREATE_FUNCTION_SQL: Final[str]` and `DROP_FUNCTION_SQL: Final[str]` in `invoice_sequence.py`, defining `platform.next_invoice_seq_value(p_year integer) RETURNS bigint`, `LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, platform`. Body: raise `22023` unless `p_year BETWEEN 2000 AND 9999`; `EXECUTE format('CREATE SEQUENCE IF NOT EXISTS platform.%I', 'invoice_seq_' || p_year)`; `RETURN nextval(format('platform.%I', 'invoice_seq_' || p_year)::regclass)`. Then `REVOKE ALL ON FUNCTION … FROM PUBLIC` and, inside a `DO` block, `GRANT EXECUTE … TO sacco_app` only if that role exists.
- Migration 017 executes `CREATE_FUNCTION_SQL` (upgrade) / `DROP_FUNCTION_SQL` (downgrade).

- [ ] **Step 1: Write the failing tests** (append to `test_invoice_numbering.py`, same style)
- `test_invoice_seq_function_rejects_out_of_range_year`: `SELECT platform.next_invoice_seq_value(1999)` raises `sqlalchemy.exc.DBAPIError`.
- `test_invoice_number_uses_definer_function`: after `DROP SEQUENCE IF EXISTS platform.invoice_seq_2098`, `_next_invoice_number(today=date(2098,1,1)) == "INV-2098-000001"`, and `SELECT count(*) FROM pg_proc WHERE proname='next_invoice_seq_value'` is 1. Clean up the sequence.

- [ ] **Step 2: Run** `make test-fast T=tests/platform_/billing/test_invoice_numbering.py` → the two new tests FAIL (function does not exist).

- [ ] **Step 3: Implement** the module, migration 017, the conftest install (execute `CREATE_FUNCTION_SQL` after the platform tables are created), and change `_next_invoice_number` to `SELECT platform.next_invoice_seq_value(:year)` (no DDL left in the service; update its docstring and the module docstring line 5).

- [ ] **Step 4: Run** the invoice tests + `make test-fast T=tests/platform_/billing/` → PASS. Then on dev: `make migrate` → 017 applies.

- [ ] **Step 5: Commit** `feat(billing): allocate invoice numbers through an owner-run function, no runtime DDL`

### Task 3: Tenant migration 022 — revoke money-table rewrites from the app role

**Files:**
- Create: `alembic/tenant/versions/022_app_role_money_revoke.py` (revision `"022"`, down `"021"`)
- Test: `tests/security/test_db_roles.py` (add one test)

**Interfaces:**
- Consumes: `revoke_mutation_statements` (Task 1), `APP_ROLE` (Task 1).
- Migration freezes its own `_TABLES` copy (same five as 021). Upgrade: wrap each revoke in `DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '<APP_ROLE>') THEN EXECUTE '<stmt>'; END IF; END $$`. Downgrade: same guard with `GRANT UPDATE, DELETE ON … TO <APP_ROLE>` (TRUNCATE was never granted).

- [ ] **Step 1: Write the failing test** `test_tenant_migration_022_is_noop_without_app_role`: run `run_tenant_migrations("tenant_mig22_<hex6>")` on a freshly created schema in the test DB (no `sacco_app` role exists there) — completes without error and `alembic_version` in that schema reads `"022"`. Drop the schema after. (If a full tenant upgrade is too slow, keep it — it is the real path provisioning takes.)

- [ ] **Step 2: Run** → FAIL (head is `021`).
- [ ] **Step 3: Implement** the migration.
- [ ] **Step 4: Run** the test → PASS; on dev: `docker compose run --rm --no-deps api python -m scripts.migrate_all_tenants` → `[OK]`.
- [ ] **Step 5: Commit** `feat(ledger): new tenants revoke money-table rewrites from the app role`

### Task 4: Provisioner worker, compose wiring, secrets and deploy order

**Files:**
- Modify: `app/workers/celery_app.py` (`task_routes`)
- Modify: `docker-compose.yml`, `docker-compose.staging.yml`
- Modify: `.env.staging.example`, `scripts/gen_staging_env.sh`, `scripts/deploy.sh`, `Makefile`
- Create: `scripts/add_db_role_secrets.sh`
- Test: `tests/workers/test_task_routes.py`

**Interfaces:**
- `celery_app.conf.task_routes = {"app.platform_.provisioning.tasks.provision_tenant": {"queue": "provisioning"}}`; constant `PROVISIONING_QUEUE = "provisioning"` in `celery_app.py`.
- Staging compose: new `db-roles` one-shot (image `sacco-api:staging`, `restart: "no"`, `command: ["python","-m","scripts.setup_db_roles"]`, `DATABASE_URL: postgresql+asyncpg://sacco:${POSTGRES_PASSWORD}@postgres:5432/sacco`, plus the two password vars). `migrate` and new `provisioner` get `DATABASE_URL: postgresql+asyncpg://sacco_owner:${DB_OWNER_PASSWORD}@postgres:5432/sacco`; `api`, `worker`, `beat` get `…sacco_app:${DB_APP_PASSWORD}…`. `provisioner`: `celery -A app.workers.celery_app worker -Q provisioning --concurrency=1 --loglevel=info -n provisioner@%h`, healthcheck `celery … inspect ping -d provisioner@$$HOSTNAME`, same depends_on as worker. `DB_OWNER_PASSWORD`/`DB_APP_PASSWORD` use `${VAR:?…}` interpolation so compose refuses to start without them.
- Dev compose: same services with fixed passwords `sacco_owner_dev` / `sacco_app_dev` (`${DB_OWNER_PASSWORD:-sacco_owner_dev}` style); `api` gets an explicit `DATABASE_URL` (today it inherits `.env`).
- `Makefile`: `db-roles` target (host-side, `DATABASE_URL` from `.env` = superuser, dev default passwords) and `migrate` runs `$(MAKE) db-roles` after `alembic upgrade head`. `make deploy` help text unchanged otherwise.
- `deploy.sh`: preflight `grep -q '^DB_OWNER_PASSWORD=.\+' .env.staging` (and app) else exit 1 pointing to `scripts/add_db_role_secrets.sh`; order: pull → build → `run --rm db-roles` → `run --rm migrate` → `run --rm migrate python -m scripts.migrate_all_tenants` → `up -d`.
- `add_db_role_secrets.sh`: for each of the two keys, append `KEY=$(openssl rand -hex 24)` only if no `^KEY=` line exists; keep mode 600; print which keys were added.

- [ ] **Step 1: Write the failing test** `tests/workers/test_task_routes.py::test_provisioning_runs_on_its_own_queue`: the queue Celery's router resolves for `"app.platform_.provisioning.tasks.provision_tenant"` (via `celery_app.amqp.router.route(...)`) is named `"provisioning"`, and a registered non-provisioning task (pick one from `celery_app.tasks`, e.g. the outbox publisher) resolves to `"celery"`.
- [ ] **Step 2: Run** `make test-fast T=tests/workers/test_task_routes.py` → FAIL.
- [ ] **Step 3: Implement** routing, both compose files, env/secret scripts, deploy.sh, Makefile.
- [ ] **Step 4: Verify**
  - `make test-fast T=tests/workers/test_task_routes.py` → PASS.
  - `docker compose config -q` and `DB_OWNER_PASSWORD=x DB_APP_PASSWORD=y POSTGRES_PASSWORD=z docker compose -f docker-compose.staging.yml --env-file .env.staging.example config -q` → no errors; the same staging command without the two vars fails naming them.
  - `bash -n scripts/deploy.sh scripts/add_db_role_secrets.sh`; run `add_db_role_secrets.sh` against a scratch copy of `.env.staging.example` twice → second run adds nothing.
  - Dev smoke: `make db-roles && docker compose up -d --build api worker beat provisioner`; api `/readyz` 200; in psql, `pg_get_userbyid(nspowner)` for `platform` and the dev tenant = `sacco_owner`; create a tenant through `POST /platform/tenants` (superuser token, see `run` skill) and poll until `active`; `docker compose logs provisioner` shows `provision.step_ok` and `worker` logs do not; new schema owner is `sacco_owner`; a tenant-scoped GET on it returns 200 via the api (running as `sacco_app`); `docker compose exec postgres psql -U sacco_app -d sacco -c "ALTER TABLE <tenant>.journal_entries DISABLE TRIGGER ALL"` fails with "must be owner".
- [ ] **Step 5: Commit** `feat(deploy): run the app as a DML-only DB role; provisioning gets its own owner-role worker`

### Task 5: Docs and full-suite check

**Files:**
- Modify: `docs/security/launch-readiness-review.md` (tick C2 with commit refs; note infra still on superuser), `docs/security/threat-model.md`, `docs/security/secrets-management.md` (two passwords; rotation = edit `.env.staging`, redeploy — `db-roles` re-sets them), `docs/deployment/hetzner-staging-guidebook.md` (services table: `db-roles`, `provisioner`; deploy steps; existing-host step: run `scripts/add_db_role_secrets.sh` once before the first deploy of this change; troubleshooting: "permission denied for table X" → re-run `db-roles`; escape hatch), `docs/tenant-offboarding.md` restore runbook (re-run `db-roles` after a manual restore), `app/modules/ledger/append_only.py` module docstring (lock now holds against the app role), `CLAUDE.md` (Infrastructure: provisioner + roles; rule 4 note).

- [ ] **Step 1:** Write the doc changes.
- [ ] **Step 2: Run** `make test` (full suite, NOT alongside vitest) → green except known pre-existing flakes listed in memory; `ruff check app tests scripts` and `mypy app` clean.
- [ ] **Step 3: Commit** `docs: record the owner/app DB role split and its rollout`
