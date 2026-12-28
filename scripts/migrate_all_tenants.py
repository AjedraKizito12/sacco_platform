#!/usr/bin/env python3
"""Run Alembic tenant migrations for every provisioned tenant schema.

Usage (from project root; run as a module so the real ``app`` package wins
over the stub the Docker image installs into site-packages):
    DATABASE_URL=postgresql+asyncpg://... python -m scripts.migrate_all_tenants

``scripts/deploy.sh`` runs this after the platform migrations on every deploy.
Exits 0 if all tenants migrated successfully, 1 if any failed.
"""
import os
import re
import sys
from typing import Any

import psycopg2  # type: ignore[import-untyped]

from app.platform_.provisioning.migrations import run_tenant_migrations

_SCHEMA_RE = re.compile(r"^tenant_[a-z0-9_]{1,40}$")

# Provisioned tenants (active or suspended — a suspended tenant can be
# reactivated, so its schema must keep pace with the code) whose schema still
# exists. Pending/provisioning/failed tenants are left to the provisioning
# task, which runs migrations itself; physically archived tenants have had
# their schema dropped by the offboarding pipeline.
_SELECT_SCHEMAS = """
    SELECT t.schema_name
      FROM platform.tenants t
      JOIN pg_catalog.pg_namespace n ON n.nspname = t.schema_name
     WHERE t.status IN ('active', 'suspended')
     ORDER BY t.schema_name
"""


def get_tenant_schemas(conn: Any) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(_SELECT_SCHEMAS)
        rows: list[tuple[str]] = cur.fetchall()
    return [row[0] for row in rows]


def _migrate_tenant(schema_name: str) -> bool:
    if not _SCHEMA_RE.match(schema_name):
        print(f"[SKIP] {schema_name!r} — invalid schema name", file=sys.stderr)
        return False
    try:
        run_tenant_migrations(schema_name)
        print(f"[OK]   {schema_name}")
        return True
    except Exception as exc:
        print(f"[FAIL] {schema_name}\n{exc}", file=sys.stderr)
        return False


def main() -> None:
    sync_url = re.sub(r"^postgresql\+asyncpg", "postgresql", os.environ["DATABASE_URL"])
    conn = psycopg2.connect(sync_url)
    try:
        schemas = get_tenant_schemas(conn)
    finally:
        conn.close()
    print(f"Found {len(schemas)} provisioned tenant schema(s)")
    failed = [s for s in schemas if not _migrate_tenant(s)]
    if failed:
        print(f"\nFailed tenants: {failed}", file=sys.stderr)
        sys.exit(1)
    print(f"\nAll {len(schemas)} tenant(s) migrated successfully.")


if __name__ == "__main__":
    main()
