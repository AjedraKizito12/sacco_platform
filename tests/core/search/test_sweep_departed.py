"""The daily sweep removes the documents of SACCOs that no longer exist.

Every test uses its own throwaway index, never the ``sacco_*`` ones: the local
Elasticsearch may be shared with a running app whose tenants this test DB does
not know.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from structlog.testing import capture_logs

from app.core.search import sweep
from app.core.search.client import get_search_client
from app.core.search.indexes import INDEX_MAPPINGS, MEMBERS_INDEX
from app.core.search.registry import SEARCH_ENTITIES, SearchEntity


@dataclass
class Env:
    engine: AsyncEngine
    es: Any
    entity: SearchEntity

    async def add_docs(self, schema: str, count: int = 2) -> None:
        for _ in range(count):
            await self.es.index(
                index=self.entity.index,
                document={"tenant_schema": schema, "full_name": "Private Person"},
                refresh=True,
            )

    async def count(self, schema: str) -> int:
        await self.es.indices.refresh(index=self.entity.index)
        found = await self.es.count(
            index=self.entity.index, query={"term": {"tenant_schema": schema}}
        )
        return int(found["count"])

    async def add_tenant(self, schema: str, **state: Any) -> None:
        row = {
            "status": "active", "is_active": True, "lifecycle_state": "active",
            "subscription_status": "active", **state,
        }
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO platform.tenants (id, slug, schema_name, name, status, "
                    "is_active, lifecycle_state, subscription_status, created_at, updated_at) "
                    "VALUES (gen_random_uuid(), :schema, :schema, 'T', :status, :is_active, "
                    ":lifecycle_state, :subscription_status, now(), now())"
                ),
                {"schema": schema, **row},
            )

    async def sweep(self) -> None:
        await sweep._sweep_departed_tenants(self.engine, self.es, [self.entity])


def _schema() -> str:
    return f"tenant_sweep_{uuid.uuid4().hex[:10]}"


# The clients must live on the test's own event loop, not the session-wide one
# that ``test_engine`` (needed here only for its schemas) runs on.
@pytest_asyncio.fixture(loop_scope="function")
async def env(test_engine: AsyncEngine) -> AsyncGenerator[Env, None]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    es = get_search_client()
    if not await es.ping():
        await es.close()
        await engine.dispose()
        pytest.skip("Elasticsearch unreachable")
    member = next(e for e in SEARCH_ENTITIES if e.entity_type == "member")
    entity = replace(member, index=f"test_sweep_{uuid.uuid4().hex}")
    await es.indices.create(
        index=entity.index,
        mappings=INDEX_MAPPINGS[MEMBERS_INDEX]["mappings"],
        settings={"number_of_replicas": 0},
    )
    try:
        yield Env(engine, es, entity)
    finally:
        await es.indices.delete(index=entity.index)
        await es.close()
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM platform.tenants WHERE schema_name LIKE 'tenant\\_sweep\\_%'")
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_removes_a_departed_tenant_and_logs_only_counts(env: Env) -> None:
    kept, gone = _schema(), _schema()
    await env.add_tenant(kept)
    await env.add_docs(kept)
    await env.add_docs(gone, 3)

    with capture_logs() as logs:
        await env.sweep()

    assert await env.count(gone) == 0
    assert await env.count(kept) == 2
    assert logs == [
        {
            "event": "search.swept_departed_tenant", "log_level": "info",
            "index": env.entity.index, "scope": gone, "deleted": 3,
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        {"status": "suspended", "subscription_status": "suspended"},
        {"is_active": False},
        {"status": "pending", "is_active": False},
        {"status": "provisioning", "is_active": False},
        {"status": "failed", "is_active": False},
        {"lifecycle_state": "cancelled"},
        {"lifecycle_state": "read_only"},
        {"lifecycle_state": "archived"},
        {"lifecycle_state": "hard_deleted"},
    ],
    ids=lambda s: "-".join(str(v) for v in s.values()),
)
async def test_keeps_a_tenant_that_still_exists(env: Env, state: dict[str, Any]) -> None:
    schema, gone = _schema(), _schema()
    await env.add_tenant(schema, **state)
    await env.add_docs(schema)
    await env.add_docs(gone)

    await env.sweep()

    assert await env.count(schema) == 2
    assert await env.count(gone) == 0  # the sweep did run


@pytest.mark.asyncio
async def test_keeps_a_tenant_created_while_the_sweep_runs(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.add_tenant(_schema())
    new = _schema()
    read_index = sweep._indexed_schemas

    async def then_create(es: Any, entity: SearchEntity) -> set[str]:
        found = await read_index(es, entity)
        await env.add_tenant(new)
        await env.add_docs(new)
        return found | {new}

    monkeypatch.setattr(sweep, "_indexed_schemas", then_create)
    await env.sweep()

    assert await env.count(new) == 2


@pytest.mark.asyncio
async def test_deletes_nothing_when_the_tenant_table_is_empty(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def empty(_: AsyncEngine) -> set[str]:
        return set()

    schema = _schema()
    await env.add_docs(schema)
    monkeypatch.setattr(sweep, "_existing_schemas", empty)

    with capture_logs() as logs:
        await env.sweep()

    assert await env.count(schema) == 2
    assert [(e["event"], e["reason"]) for e in logs] == [
        ("search.sweep_departed_skipped", "no_tenants")
    ]


@pytest.mark.asyncio
async def test_deletes_nothing_when_the_tenant_table_cannot_be_read(env: Env) -> None:
    schema = _schema()
    await env.add_docs(schema)
    broken = create_async_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")

    with capture_logs() as logs:
        await sweep._sweep_departed_tenants(broken, env.es, [env.entity])
    await broken.dispose()

    assert await env.count(schema) == 2
    assert [(e["event"], e["reason"]) for e in logs] == [
        ("search.sweep_departed_skipped", "read_failed")
    ]


@pytest.mark.asyncio
async def test_the_daily_task_includes_the_departed_step(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = _schema()
    await env.add_tenant(_schema(), is_active=False)
    await env.add_docs(gone)
    monkeypatch.setattr(sweep, "SEARCH_ENTITIES", [env.entity])

    await sweep._run(env.engine.url.render_as_string(hide_password=False))

    assert await env.count(gone) == 0
