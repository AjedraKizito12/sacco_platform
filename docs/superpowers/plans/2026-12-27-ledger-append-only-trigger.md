# Ledger Append-Only Trigger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Postgres reject `UPDATE`, `DELETE` and `TRUNCATE` on the five tenant money tables, with the whole test suite running under that lock.

**Architecture:** One module owns the trigger SQL (`app/modules/ledger/append_only.py`). Tenant migration 021 installs it; `tests/conftest.py` installs the same SQL into the `create_all` test schema. Test cleanups delete under `SET LOCAL session_replication_role = replica` via one test-only helper; app code may never use that switch.

**Tech Stack:** PostgreSQL 16 plpgsql triggers, Alembic (tenant branch), SQLAlchemy 2.0 async, pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-27-ledger-append-only-trigger-design.md`

## Global Constraints

- Protected tables, exactly: `journal_entries`, `journal_lines`, `savings_transactions`, `share_transactions`, `loan_repayments`.
- Blocked: row-level `UPDATE` and `DELETE` (`BEFORE … FOR EACH ROW`) and `TRUNCATE` (`BEFORE TRUNCATE … FOR EACH STATEMENT`). `INSERT` stays allowed.
- No bypass inside the trigger (no GUC check, no role check). The only escape is Postgres's superuser-only `session_replication_role = replica`, and only test code may use it.
- Objects live in the tenant schema (resolved by `search_path`), never `public`. Install and uninstall are idempotent.
- Error message contains the table name and the operation and the phrase `is append-only`.
- Run backend tests only as `make test` / `make test-fast T=…` with the venv active (never bare `pytest` — see `tests/conftest.py` guard).
- Commits: local git user, no AI trailers, no `--author`.

## Review Focus

- **Hidden ORM UPDATEs in app paths** (e.g. SQLAlchemy nulling a FK on a ledger row): expect the full suite to surface them with the lock on. Covered by Task 2 Step 6 (full suite) — any app-code failure is a real bug to fix, never a cleanup to bypass.
- **Re-running the install** (conftest across sessions, a migration re-applied on a tenant that already has it): expect no error. Test `test_install_is_idempotent` in Task 1.
- **Objects landing in `public`** because of search_path: expect the function in the tenant schema. Test `test_function_lives_in_tenant_schema` in Task 1.
- **Freshly provisioned tenants**: expect the lock via real migrations to head. Test `test_migration_021_installs_and_removes_lock` in Task 1.
- **Offboarding archival (`pg_dump --schema`)**: expect the dump to carry the function and triggers so a restored schema is still locked. Manual check in Task 3 Step 3.

---

### Task 1: Trigger module + migration 021

**Files:**
- Create: `app/modules/ledger/append_only.py`
- Create: `alembic/tenant/versions/021_ledger_append_only.py`
- Test: `tests/modules/ledger/test_append_only.py`

**Interfaces:**
- Produces:
  - `APPEND_ONLY_TABLES: tuple[str, ...]` — the five names, in the order listed above.
  - `install_statements() -> list[str]` — `CREATE OR REPLACE FUNCTION reject_append_only_mutation()` plus, per table, `DROP TRIGGER IF EXISTS` + `CREATE TRIGGER` for `<table>_append_only_row` and `<table>_append_only_truncate`. One SQL statement per list item (asyncpg executes one statement per call).
  - `uninstall_statements() -> list[str]` — drops every trigger, then the function (`IF EXISTS`).
  - Migration `revision = "021"`, `down_revision = "020"`; `upgrade()` / `downgrade()` run those lists via `op.execute`.

- [ ] **Step 1: Write the failing tests** in `tests/modules/ledger/test_append_only.py`. Each DB test creates its own throwaway schema (e.g. `tenant_ao_<uuid8>`) on `test_engine`, sets `search_path` to it, creates a minimal one-column table per name in `APPEND_ONLY_TABLES` (`id int`), runs `install_statements()`, and drops the schema `CASCADE` in a `finally`.

```python
def test_append_only_tables_are_the_five_money_tables():
    assert APPEND_ONLY_TABLES == (
        "journal_entries", "journal_lines", "savings_transactions",
        "share_transactions", "loan_repayments",
    )

@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
async def test_insert_allowed_update_delete_truncate_rejected(table, locked_schema):
    # INSERT INTO {table} VALUES (1) succeeds
    # each of UPDATE {table} SET id = 2 / DELETE FROM {table} / TRUNCATE {table}
    # raises sqlalchemy.exc.DBAPIError whose str contains table, the op
    # ("UPDATE" / "DELETE" / "TRUNCATE") and "is append-only"

async def test_install_is_idempotent(locked_schema):
    # running install_statements() a second time raises nothing,
    # and DELETE is still rejected afterwards

async def test_function_lives_in_tenant_schema(locked_schema):
    # SELECT n.nspname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    # WHERE p.proname = 'reject_append_only_mutation'  ->  [locked_schema] only

async def test_uninstall_removes_lock(locked_schema):
    # after uninstall_statements(): DELETE succeeds and no trigger named
    # '%_append_only_%' remains in pg_trigger for the schema

def test_app_code_never_disables_triggers():
    # walk app/ (*.py) — no file contains "session_replication_role"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `make test-fast T=tests/modules/ledger/test_append_only.py`
Expected: collection error — `ModuleNotFoundError: app.modules.ledger.append_only`.

- [ ] **Step 3: Implement `app/modules/ledger/append_only.py`** with the interfaces above. The plpgsql function raises with `TG_TABLE_NAME` and `TG_OP` in the message; pick a fitting SQLSTATE (e.g. `42501`). Every path raises; it never returns a row. Module docstring: why (rule 4), the five tables, and that the only escape is superuser `session_replication_role` for test cleanup.

- [ ] **Step 4: Run the module tests and confirm they pass**

Run: `make test-fast T=tests/modules/ledger/test_append_only.py`
Expected: all pass.

- [ ] **Step 5: Add the migration test** to the same file:

```python
def test_migration_021_installs_and_removes_lock(test_engine):
    # schema = "tenant_ao_mig_<uuid8>"; run_tenant_migrations(schema) (sync, real
    # migrations to head). Assert pg_trigger has 10 triggers named
    # '%_append_only_%' on tables in that schema. Then alembic command.downgrade
    # to "020" with the same Config + cfg.attributes["tenant_schema"] that
    # run_tenant_migrations builds, and assert 0 such triggers. DROP SCHEMA in finally.
```

Run: `make test-fast T=tests/modules/ledger/test_append_only.py::test_migration_021_installs_and_removes_lock`
Expected: FAIL — 0 triggers after upgrade (no migration 021 yet).

- [ ] **Step 6: Write `alembic/tenant/versions/021_ledger_append_only.py`** following `020_member_exports.py`'s header style. Re-run Step 5's command. Expected: PASS.

- [ ] **Step 7: Lint, type-check, commit**

Run: `ruff check app tests && mypy app` — expected clean.

```bash
git add app/modules/ledger/append_only.py alembic/tenant/versions/021_ledger_append_only.py tests/modules/ledger/test_append_only.py
git commit -m "feat(ledger): enforce append-only money tables with a Postgres trigger"
```

---

### Task 2: Run the whole suite under the lock

**Files:**
- Create: `tests/ledger_lock.py`
- Modify: `tests/conftest.py` (inside `test_engine`, right after `create_all`)
- Modify (cleanup blocks): `tests/modules/dashboard/test_service.py`, `tests/modules/fees/test_api.py`, `tests/modules/fees/test_service.py`, `tests/modules/credit/test_service.py`, `tests/modules/credit/test_restructuring_service.py`, `tests/modules/credit/test_guarantor_service.py`, `tests/modules/ledger/test_service.py`, `tests/modules/savings/test_service.py`, `tests/modules/shares/test_service.py`, `tests/modules/reporting/test_member_statement.py`, `tests/modules/reporting/test_income_statement.py`, `tests/modules/reporting/test_trial_balance.py`, `tests/modules/reporting/test_fee_collection.py`, `tests/modules/reporting/test_savings_statement.py`

**Interfaces:**
- Consumes: `install_statements()` from Task 1.
- Produces: `async def allow_ledger_cleanup(session: AsyncSession) -> None` in `tests/ledger_lock.py` — executes `SET LOCAL session_replication_role = replica` on the session's current transaction. Docstring: test-only; lasts until that transaction commits or rolls back; never import from `app/`.

- [ ] **Step 1: Install the lock in the test schema.** In `tests/conftest.py`, after `run_sync(Base.metadata.create_all)` (search_path already `tenant_test, platform`), execute each of `install_statements()`.

- [ ] **Step 2: Watch the cleanups fail.**

Run: `make test-fast T=tests/modules/ledger/test_service.py`
Expected: errors containing `is append-only` from the cleanup fixture.

- [ ] **Step 3: Write `tests/ledger_lock.py`** with `allow_ledger_cleanup` as specified.

- [ ] **Step 4: Convert each cleanup site** in the files listed above: call `await allow_ledger_cleanup(session)` at the start of the transaction that runs the deletes (before the first delete on any of the five tables), leaving the delete statements and their child-first order unchanged. Where a site is simpler rewritten not to delete at all, that is the implementer's call.

- [ ] **Step 5: Run the converted files.**

Run: `make test-fast T="tests/modules/ledger tests/modules/savings tests/modules/shares tests/modules/fees tests/modules/credit tests/modules/dashboard tests/modules/reporting"`
Expected: pass. (Running only this subset was known to have isolation failures on `main`; if any remain, compare against Step 6 before treating them as regressions.)

- [ ] **Step 6: Run the full suite.**

Run: `make test`
Expected: all pass (1243 + Task 1's tests). Any failure containing `is append-only` that does NOT come from a test cleanup is an app-code UPDATE/DELETE on a ledger row: stop and report it — fix the app path, never add the helper to app code.

- [ ] **Step 7: Lint and commit.**

Run: `ruff check app tests` — expected clean.

```bash
git add tests/ledger_lock.py tests/conftest.py tests/modules
git commit -m "test: run the suite with the ledger append-only lock installed"
```

---

### Task 3: Roll out to dev and update the docs

**Files:**
- Modify: `CLAUDE.md` (rule 4; the "What NOT to do" financial-tables line)
- Modify: `docs/security/launch-readiness-review.md` (section C, ledger item)
- Modify: `docs/security/threat-model.md` (ledger tampering entry under the ledger context)

- [ ] **Step 1: Migrate the dev tenant.**

Run (project root, venv active): `set -a && . ./.env && set +a && python scripts/migrate_all_tenants.py`
Expected: exit 0; `tenant_vgs_staff_sacco` upgraded to 021.

- [ ] **Step 2: Prove it on dev.**

Run: `docker compose exec -T postgres psql -U sacco -d sacco -c "BEGIN; SET LOCAL search_path TO tenant_vgs_staff_sacco; UPDATE journal_entries SET description = description; ROLLBACK;"`
Expected: `ERROR: … journal_entries is append-only …` (the dev tenant has journal rows from the disbursement smoke test).

- [ ] **Step 3: Archival dump carries the lock.**

Run: `docker compose exec -T postgres pg_dump -U sacco -d sacco --schema=tenant_vgs_staff_sacco --schema-only | grep -cE "reject_append_only_mutation|_append_only_(row|truncate)"`
Expected: ≥ 11 (the function + 10 triggers).

- [ ] **Step 4: Update docs.**
  - `CLAUDE.md` rule 4: list the five real tables (drop the non-existent `account_transactions`) and state it is enforced by Postgres triggers (`app/modules/ledger/append_only.py`, tenant migration 021); test cleanup uses `tests/ledger_lock.py`, app code never touches `session_replication_role`.
  - Launch-readiness review C: tick the ledger append-only item with the commit reference.
  - Threat model: ledger tampering mitigation now includes DB-level enforcement.

- [ ] **Step 5: Rebuild containers and commit.**

Run: `docker compose build api && docker compose up -d api worker beat` — expected all `Up`, api `(healthy)`.

```bash
git add CLAUDE.md docs/security/launch-readiness-review.md docs/security/threat-model.md
git commit -m "docs: record DB-level ledger append-only enforcement"
```

**Staging/production do NOT pick this up on deploy.** `scripts/deploy.sh` runs the `migrate` service, which is `alembic upgrade head` for the *platform* branch only; tenant migrations need `scripts/migrate_all_tenants.py` run on the host. Do not change the deploy script in this plan and do not deploy — report it in the final summary as a decision for the user (it affects every tenant migration, not just 021).
