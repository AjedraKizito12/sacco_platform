"""Which tenants scripts/migrate_all_tenants.py upgrades on deploy."""
import re
import uuid
from datetime import UTC, datetime

import psycopg2  # type: ignore[import-untyped]
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.platform_.models import Tenant
from scripts.migrate_all_tenants import get_tenant_schemas


def _sync_url(engine: AsyncEngine) -> str:
    url = engine.url.render_as_string(hide_password=False)
    return re.sub(r"^postgresql\+asyncpg", "postgresql", url)


async def test_selects_provisioned_tenants_whose_schema_exists(
    test_engine: AsyncEngine,
) -> None:
    tag = uuid.uuid4().hex[:6]
    cases = {
        # schema_name: (status, is_active, create the schema?)
        f"tenant_mt_active_{tag}": ("active", True, True),
        # Suspension clears is_active; the schema still needs new migrations
        # or it falls behind the code that will serve it on reactivation.
        f"tenant_mt_suspended_{tag}": ("suspended", False, True),
        # The provisioning task runs migrations itself.
        f"tenant_mt_provisioning_{tag}": ("provisioning", False, True),
        f"tenant_mt_failed_{tag}": ("failed", False, True),
        # Physically archived: the infra pipeline dropped the schema.
        f"tenant_mt_dropped_{tag}": ("active", True, False),
    }
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        for schema, (status, is_active, create) in cases.items():
            s.add(
                Tenant(
                    slug=schema.removeprefix("tenant_").replace("_", "-"),
                    schema_name=schema,
                    name=schema,
                    status=status,
                    is_active=is_active,
                    created_at=now,
                    updated_at=now,
                )
            )
            if create:
                await s.execute(text(f"CREATE SCHEMA {schema}"))
    try:
        conn = psycopg2.connect(_sync_url(test_engine))
        try:
            selected = set(get_tenant_schemas(conn)) & set(cases)
        finally:
            conn.close()
        assert selected == {
            f"tenant_mt_active_{tag}",
            f"tenant_mt_suspended_{tag}",
        }
    finally:
        async with factory() as s, s.begin():
            for schema in cases:
                await s.execute(text(f"DROP SCHEMA IF EXISTS {schema}"))
            await s.execute(
                text("DELETE FROM platform.tenants WHERE schema_name = ANY(:names)"),
                {"names": list(cases)},
            )
