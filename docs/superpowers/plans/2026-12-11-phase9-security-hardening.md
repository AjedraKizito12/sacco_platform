# Phase 9 — Security Assessment & Hardening (Internal Engineering Slice) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the buildable half of Phase 9 — tenant/member isolation proof, HTTP security headers, dependency-vulnerability visibility, and a security-incident log — while the external pentest, secrets-vendor provisioning, and tabletop exercise stay documented TODOs.

**Architecture:** A new platform-schema module (`app/platform_/security/`, mirroring the Phase 4 `ops` module) holds a daily Python-only dependency scan and a manually-maintained incident log. A new outermost ASGI middleware stamps security headers on every response. A new top-level test suite proves existing cross-tenant/cross-member contracts actually hold. Two portal surfaces (extend `/platform/settings/security`, add `/platform/security/incidents`) expose it all read-only except incident CRUD.

**Tech Stack:** FastAPI/SQLAlchemy 2.0 async/Alembic (existing), Celery beat (existing), `pip-audit` (new base dependency), GitHub Actions (`security-scan.yml`, new), Next.js 15 portal with `@sacco/ui` `DataTable`/`FormField`/`StatusBadge` (existing).

**Spec:** `docs/superpowers/specs/2026-12-11-security-assessment-hardening-design.md` — read it before starting; this plan assumes its §3 deviations (especially §3.6–§3.9, all added after a builder-check pass found real bugs: `pip-audit` must be a base dep, npm scanning is CI-only, there's no severity data, CI is report-only initially) as settled fact.

## Global Constraints

- CSP header value, verbatim: `default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'`.
- Permissions-Policy header value, verbatim: `geolocation=(), camera=(), microphone=(), payment=()`.
- HSTS header value, verbatim: `max-age=31536000; includeSubDomains` — only set when `get_settings().app_env == "production"`.
- `SecurityHeadersMiddleware` must be registered **after** `request_id_middleware` in `app/main.py` (last in source = outermost in Starlette's reverse-registration stack).
- `/docs`, `/redoc`, `/openapi.json` disabled (`None`) in the `FastAPI(...)` constructor when `app_env == "production"`; in all other envs, CSP (only CSP, not the other headers) is skipped on exactly those three paths.
- New platform migration number is `016` (current head is `015`). No tenant-schema migration in this phase.
- `pip-audit` is a **base** dependency in `pyproject.toml` (not `[project.optional-dependencies].dev`) — the Dockerfile's runtime image only installs base deps, and the `scan_dependencies` beat runs in that image.
- `dependency_scan_results` has no severity columns — only `vulnerability_count` (int) and `findings` (jsonb list, no severity field, because `pip-audit`'s output has none).
- npm/pnpm scanning never writes to `dependency_scan_results`; it only runs in CI. Don't build a pipe for it.
- `security-scan.yml`'s `python-audit` and `portal-audit` jobs always exit 0 (report-only) in this phase. Only `dependency-review` (on `pull_request`, diff-based) may actually fail a PR.
- Portal permission strings follow the existing `platform.security.*` namespace (see `platform.security.jwt_keys.read` already in `admin/apps/portal/src/auth/permissions.ts`): add `platform.security.dependencies.read` (min role `support`), `platform.security.incidents.read` (min role `support`), `platform.security.incidents.write` (min role `admin`).
- Backend gates: `CurrentSupport` for all GETs under `/platform/security/*`, `CurrentAdmin` for incident POST/PATCH — both from `app.platform_.auth`.
- `security_incidents` uses `AuditableMixin` (unlike `backup_runs`/`member_exports`); no maker-checker on its CRUD.
- No new top-level docs directory conflicts: `docs/security/` does not exist yet.

## Review Focus

- **Security headers on non-2xx responses.** A 404 (unmatched route), a 422 (validation error), and a 429 (rate-limited) must all still carry every header — easy to accidentally test only the happy path. Pinned in Task 1.
- **The `/docs` CSP-skip must be exact-path, not prefix, and only in non-production.** A naive `request.url.path.startswith("/docs")` would also skip CSP on an unrelated future route like `/docs-export`. Pinned in Task 1.
- **HSTS must key off `app_env`, not the request's visible scheme.** Staging terminates TLS at Caddy and proxies plain HTTP to the `api` container, so gating on `request.url.scheme == "https"` would never fire in the one environment that needs it. Pinned in Task 1.
- **A scanner crash must be distinguishable from a clean scan with findings.** If `pip-audit` itself fails to run (e.g., can't reach the vulnerability DB), the beat must not silently record a false "0 vulnerabilities" row — that's worse than no data. Pinned in Task 4.
- **Dependency-finding descriptions render as plain text in the portal, never raw HTML.** `pip-audit` descriptions are free-text (sometimes markdown-shaped) from advisory databases — an untrusted-ish external source. Ties to the existing hard contract (admin portal contract E: no `dangerouslySetInnerHTML`). Pinned in Task 9.

---

## Task 1: Security headers middleware + production docs lockdown

**Files:**
- Create: `app/core/security/__init__.py`
- Create: `app/core/security/headers.py`
- Modify: `app/main.py` (constructor + middleware registration)
- Test: `tests/core/security/test_headers.py`

**Interfaces:**
- Produces: `SecurityHeadersMiddleware` (Starlette `BaseHTTPMiddleware` subclass), importable as `from app.core.security.headers import SecurityHeadersMiddleware`.

- [ ] **Step 1: Write the failing tests** in `tests/core/security/test_headers.py`, using FastAPI's `TestClient` against a minimal throwaway `FastAPI()` app with `SecurityHeadersMiddleware` added (don't boot the real `app.main.app` for these — keep them pure-unit). **Settings note:** `get_settings` is `@lru_cache`-decorated (`app/core/config.py`); the correct way to flip it per-test — already established in `tests/core/rate_limit/test_middleware.py`'s `_clear_settings_cache` autouse fixture — is `monkeypatch.setenv("APP_ENV", ...)` + `get_settings.cache_clear()`, NOT `monkeypatch.setattr("app.core.config.get_settings", ...)` (that would only rebind the name in the `app.core.config` module, not the already-imported reference inside `headers.py`):

```python
import pytest
from fastapi import FastAPI, Query
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security.headers import SecurityHeadersMiddleware


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/ok")
    def ok():
        return {"ok": True}

    @app.get("/validated")
    def validated(q: str = Query(...)):
        return {"q": q}

    return TestClient(app, raise_server_exceptions=False)


def test_sets_baseline_headers_on_2xx(client):
    r = client.get("/ok")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Permissions-Policy"] == "geolocation=(), camera=(), microphone=(), payment=()"
    assert r.headers["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    )

def test_sets_headers_on_404(client):
    r = client.get("/does-not-exist")
    assert r.status_code == 404
    assert "Content-Security-Policy" in r.headers

def test_sets_headers_on_422(client):
    r = client.get("/validated")  # omits required query param q
    assert r.status_code == 422
    assert "X-Frame-Options" in r.headers

def test_no_hsts_outside_production(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    r = client.get("/ok")
    assert "Strict-Transport-Security" not in r.headers

def test_hsts_in_production_regardless_of_scheme(monkeypatch, client):
    # Simulates Caddy terminating TLS and proxying plain HTTP to the app.
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    r = client.get("/ok")  # TestClient always uses http://testserver
    assert r.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"

def test_csp_skipped_only_on_exact_docs_paths_in_dev(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert "Content-Security-Policy" not in r.headers
    r = client.get("/docs-not-real")
    assert "Content-Security-Policy" in r.headers

def test_csp_present_on_docs_paths_in_production(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    r = client.get("/docs")
    assert "Content-Security-Policy" in r.headers
```

(The throwaway app never sets `docs_url=None`, so `/docs`/`/redoc`/`/openapi.json` always resolve to a real Swagger/ReDoc response regardless of `APP_ENV` — that's correct here, since Task 1 Step 5's production `docs_url=None` lockdown is a separate, `app/main.py`-only concern from the middleware's own CSP-skip logic being tested in isolation.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/core/security/test_headers.py -v`
Expected: FAIL — `ModuleNotFoundError: app.core.security.headers`

- [ ] **Step 3: Implement `SecurityHeadersMiddleware` in `app/core/security/headers.py`**

`class SecurityHeadersMiddleware(BaseHTTPMiddleware)` with `async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response`. Always call `call_next` first, then set headers on the returned response per the Global Constraints values. Read `get_settings().app_env` fresh on every dispatch (don't cache at import time — tests monkeypatch it per-call). CSP-skip check: `request.url.path in {"/docs", "/redoc", "/openapi.json"}` (set membership, not `startswith`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/core/security/test_headers.py -v`
Expected: PASS

- [ ] **Step 5: Wire into `app/main.py`**

Add `docs_url=None, redoc_url=None, openapi_url=None` to the `FastAPI(...)` constructor call, conditional on `settings.app_env == "production"` (ternary or if/else building the kwargs dict). Add `from app.core.security.headers import SecurityHeadersMiddleware` and `app.add_middleware(SecurityHeadersMiddleware)` placed in source **after** the existing `request_id_middleware` decorator (around line 188 in the current file), with a comment explaining why it must stay last (mirrors the existing comment style above `RateLimitMiddleware`).

- [ ] **Step 6: Run the full existing test suite to confirm no regression**

Run: `make test-fast T=tests/core/`
Expected: all pass, including the new file.

- [ ] **Step 7: Commit**

```bash
git add app/core/security/ app/main.py tests/core/security/
git commit -m "feat(security): add SecurityHeadersMiddleware + production docs lockdown"
```

---

## Task 2: `pip-audit` dependency + CI dependency-scanning workflow

**Files:**
- Modify: `pyproject.toml` (add `pip-audit` to base `dependencies`)
- Create: `.github/workflows/security-scan.yml`

**Interfaces:**
- Produces: `pip-audit` importable/runnable in any environment that installs the base package (including the runtime Docker image) — Task 4's beat depends on this being present.

- [ ] **Step 1: Add `"pip-audit>=2.7"` to `pyproject.toml`'s `[project] dependencies` list** (not `[project.optional-dependencies].dev`), alongside `openpyxl` per the Global Constraints.

- [ ] **Step 2: Install and verify locally**

Run: `pip install -e .` then `pip-audit --format=json | head -c 200`
Expected: valid JSON starting with `{"dependencies":`

- [ ] **Step 3: Write `.github/workflows/security-scan.yml`**

Three jobs, mirroring the structure/style of the existing `.github/workflows/lint.yml`:
- `python-audit`: checkout, setup-python (3.11, matching `lint.yml`), `pip install -e .`, `pip-audit --format=json | tee pip-audit-report.json`, upload as artifact (`actions/upload-artifact`). The step running `pip-audit` ends with `|| true` so a non-zero exit (found vulnerabilities) doesn't fail the job — report-only per Global Constraints.
- `portal-audit`: checkout, setup-node (22, matching `admin/package.json` engines), `corepack enable`, `pnpm install --frozen-lockfile` (cwd `admin/`), `pnpm audit --json | tee pnpm-audit-report.json || true`, upload as artifact.
- `dependency-review`: `if: github.event_name == 'pull_request'`, single step `actions/dependency-review-action@v4` (no `|| true` — this one can actually fail the PR per Global Constraints, since it only flags newly-introduced vulnerabilities in the diff).

Triggers: `on: push`, `pull_request`, and `schedule: - cron: '0 6 * * *'` (daily, matches the `scan_dependencies` beat's intent at the CI layer).

- [ ] **Step 4: Verify the workflow YAML is well-formed**

Run: `python3 -c "import yaml; yaml.safe_load(open('.github/workflows/security-scan.yml'))"`
Expected: no exception.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml .github/workflows/security-scan.yml
git commit -m "feat(security): pip-audit base dependency + CI dependency-scan workflow"
```

(The workflow's actual behavior on GitHub can only be verified by a real run after this merges — same as the existing Lint workflow — not a blocker for this task.)

---

## Task 3: `platform.dependency_scan_results` + `platform.security_incidents` (migration + models)

**Files:**
- Create: `app/platform_/security/__init__.py`
- Create: `app/platform_/security/models.py`
- Create: `alembic/platform/versions/016_security.py`
- Create: `tests/platform_/security/conftest.py` (`platform_user_id` fixture — no existing fixture of this name exists anywhere in the repo, confirmed by search; `SecurityIncident.created_by_platform_user_id` carries a real FK to `platform.platform_users(id)`, unlike `BackupVerification.requested_by`, which has no FK — so a random UUID won't satisfy the constraint, an actual row is needed)
- Test: `tests/platform_/security/test_model.py`

**Interfaces:**
- Produces: `DependencyScanResult`, `SecurityIncident` SQLAlchemy models (`app.platform_.security.models`), both `{"schema": "platform"}`. `SecurityIncident(AuditableMixin, Base)`; `DependencyScanResult(Base)` (no mixin — machine-written telemetry, same reasoning as `BackupRun`). `platform_user_id` fixture (`tests/platform_/security/conftest.py`), reusable by Task 4's and Task 5's tests.

- [ ] **Step 1: Write `tests/platform_/security/conftest.py`** — a `platform_user_id` fixture depending on `platform_session`, inserting a minimal `PlatformUser` row (mirror the field set `tests/platform_/ops/test_api.py::_create_platform_user` uses: `email`, `full_name`, `is_active=True`, `role="support"`) and yielding its `id`.

- [ ] **Step 2: Write the failing model test** in `tests/platform_/security/test_model.py`, following the `tests/platform_/ops/` fixture style (a `platform_session` fixture bound to `test_engine`, per [[feedback_test_patterns]] — use `async_sessionmaker` + explicit `commit()`, not `flush()`):

```python
async def test_insert_and_read_dependency_scan_result(platform_session):
    row = DependencyScanResult(
        ecosystem="python", tool="pip-audit", vulnerability_count=2,
        findings=[{"package": "aiohttp", "advisory_id": "PYSEC-2026-2097", "fix_versions": ["3.13.4"]}],
        scanned_at=datetime.now(UTC),
    )
    platform_session.add(row)
    await platform_session.commit()
    fetched = await platform_session.get(DependencyScanResult, row.id)
    assert fetched.vulnerability_count == 2
    assert fetched.findings[0]["package"] == "aiohttp"

async def test_insert_security_incident_and_audit_row(platform_session, platform_user_id):
    from app.core.audit.models import PlatformAuditLog

    incident = SecurityIncident(
        title="Test incident", severity="high", description="...",
        detected_at=datetime.now(UTC), created_by_platform_user_id=platform_user_id,
    )
    platform_session.add(incident)
    await platform_session.commit()
    audit_rows = (await platform_session.execute(
        select(PlatformAuditLog).where(PlatformAuditLog.record_id == incident.id)
    )).scalars().all()
    assert len(audit_rows) == 1
    assert audit_rows[0].operation == "insert"
```

- [ ] **Step 4: Run to verify failure**

Run: `pytest tests/platform_/security/test_model.py -v`
Expected: FAIL — `ModuleNotFoundError` / `relation "dependency_scan_results" does not exist`

- [ ] **Step 5: Write `alembic/platform/versions/016_security.py`**, mirroring `014_backup_ops.py`'s style exactly (`revision = "016"`, `down_revision = "015"`). Columns per the spec §5 data model (both tables), including the `ix_dependency_scan_results_ecosystem_scanned_at` index and the `security_incidents.severity`/`status` check constraints (`'low','medium','high','critical'` and `'open','investigating','resolved','closed'` respectively) and the FK `created_by_platform_user_id → platform.platform_users(id)`.

- [ ] **Step 6: Run the migration against the test DB**

Run: `env -u DATABASE_URL alembic -c alembic.ini upgrade head` (against whatever DB `tests/conftest.py`'s `test_engine` points at — check its setup, likely the migration runs as part of fixture setup already; if not, run manually once to confirm no SQL errors)
Expected: no errors, `alembic_version` advances to `016`.

- [ ] **Step 7: Write `app/platform_/security/models.py`** per the Interfaces above, mirroring `app/platform_/ops/models.py`'s structure (imports, `Mapped`/`mapped_column` style, `__table_args__` tuple with constraints + `{"schema": "platform"}` last).

- [ ] **Step 8: Run tests to verify they pass**

Run: `pytest tests/platform_/security/test_model.py -v`
Expected: PASS

- [ ] **Step 9: Run lint + mypy**

Run: `make lint && make mypy`
Expected: clean

- [ ] **Step 10: Commit**

```bash
git add app/platform_/security/ alembic/platform/versions/016_security.py tests/platform_/security/test_model.py tests/platform_/security/conftest.py
git commit -m "feat(security): dependency_scan_results + security_incidents models and migration"
```

---

## Task 4: `SecurityService` + `scan_dependencies` beat

**Files:**
- Create: `app/platform_/security/schemas.py`
- Create: `app/platform_/security/service.py`
- Create: `app/platform_/security/beat.py`
- Modify: `app/workers/celery_app.py` (add to `include=[...]` and `beat_schedule={...}`)
- Test: `tests/platform_/security/test_service.py`
- Test: `tests/platform_/security/test_beat.py`

**Interfaces:**
- Consumes: `DependencyScanResult`, `SecurityIncident` from Task 3.
- Produces: `SecurityService` with `async def record_scan(self, *, ecosystem: str, tool: str, vulnerability_count: int, findings: list[dict], scanned_at: datetime) -> DependencyScanResult`, `async def list_scans(self, *, ecosystem: str | None = None, limit: int = 20) -> list[DependencyScanResult]`, `async def latest_scan(self, ecosystem: str) -> DependencyScanResult | None`, `async def create_incident(self, *, title: str, severity: str, description: str, detected_at: datetime, created_by: uuid.UUID) -> SecurityIncident`, `async def list_incidents(self, *, status: str | None = None) -> list[SecurityIncident]`, `async def get_incident(self, incident_id: uuid.UUID) -> SecurityIncident | None`, `async def update_incident(self, incident_id: uuid.UUID, *, status: str | None = None, description: str | None = None, resolved_at: datetime | None = None) -> SecurityIncident`. Celery task `app.platform_.security.beat.scan_dependencies` (name string, for `celery_app.py`'s `beat_schedule`).

- [ ] **Step 1: Write the failing service tests** in `tests/platform_/security/test_service.py` (same `platform_session` fixture pattern as Task 3):

```python
async def test_record_scan_persists_row(platform_session):
    svc = SecurityService(platform_session)
    row = await svc.record_scan(ecosystem="python", tool="pip-audit", vulnerability_count=1,
                                  findings=[{"package": "x"}], scanned_at=datetime.now(UTC))
    assert row.id is not None

async def test_latest_scan_returns_most_recent(platform_session):
    svc = SecurityService(platform_session)
    await svc.record_scan(ecosystem="python", tool="pip-audit", vulnerability_count=1, findings=[], scanned_at=datetime(2026, 1, 1, tzinfo=UTC))
    newest = await svc.record_scan(ecosystem="python", tool="pip-audit", vulnerability_count=2, findings=[], scanned_at=datetime(2026, 1, 2, tzinfo=UTC))
    assert (await svc.latest_scan("python")).id == newest.id

async def test_create_incident_defaults_status_open(platform_session, platform_user_id):
    svc = SecurityService(platform_session)
    incident = await svc.create_incident(title="t", severity="high", description="d",
                                           detected_at=datetime.now(UTC), created_by=platform_user_id)
    assert incident.status == "open"

async def test_update_incident_status_transition(platform_session, platform_user_id):
    svc = SecurityService(platform_session)
    incident = await svc.create_incident(title="t", severity="low", description="d",
                                           detected_at=datetime.now(UTC), created_by=platform_user_id)
    updated = await svc.update_incident(incident.id, status="resolved", resolved_at=datetime.now(UTC))
    assert updated.status == "resolved"
    assert updated.resolved_at is not None

async def test_get_incident_unknown_id_returns_none(platform_session):
    assert await SecurityService(platform_session).get_incident(uuid.uuid4()) is None
```

- [ ] **Step 2: Run to verify failure** — `pytest tests/platform_/security/test_service.py -v` — FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `app/platform_/security/schemas.py`** (Pydantic): `DependencyScanOut`, `SecurityIncidentOut`, `SecurityIncidentCreateIn` (`title: str`, `severity: Literal["low","medium","high","critical"]`, `description: str`, `detected_at: datetime`), `SecurityIncidentUpdateIn` (all fields optional: `status`, `description`, `resolved_at`) — mirror `app/platform_/ops/schemas.py`'s `ConfigDict(from_attributes=True)` style.

- [ ] **Step 4: Implement `app/platform_/security/service.py`** per the Interfaces signatures above, mirroring `OpsService`'s plain-class-wrapping-a-session style.

- [ ] **Step 5: Run service tests to verify they pass** — `pytest tests/platform_/security/test_service.py -v` — PASS

- [ ] **Step 6: Write the failing beat tests** in `tests/platform_/security/test_beat.py`, stubbing the subprocess call (don't actually shell out to `pip-audit` in the unit test):

```python
def test_scan_dependencies_parses_pip_audit_output(monkeypatch):
    fixture_json = json.dumps({"dependencies": [
        {"name": "aiohttp", "version": "3.11.10", "vulns": [{"id": "PYSEC-2026-2097", "fix_versions": ["3.13.4"], "description": "..."}]},
        {"name": "fastapi", "version": "0.115.5", "vulns": []},
    ]})
    monkeypatch.setattr("subprocess.run", lambda *a, **k: _FakeCompletedProcess(stdout=fixture_json, returncode=0))
    result = asyncio.run(_scan_python())
    assert result["vulnerability_count"] == 1
    assert result["findings"][0]["package"] == "aiohttp"

def test_scan_dependencies_tool_failure_is_distinguishable(monkeypatch):
    # Review Focus: a crashed scanner must not look like "0 vulnerabilities found".
    monkeypatch.setattr("subprocess.run", lambda *a, **k: _FakeCompletedProcess(stdout="", returncode=1, stderr="network error"))
    with pytest.raises(ScanToolFailed):
        asyncio.run(_scan_python())
```

(`_FakeCompletedProcess` a tiny local dataclass/namedtuple with `stdout`/`stderr`/`returncode`; `_scan_python` and `ScanToolFailed` are what Step 7 defines.)

- [ ] **Step 7: Run to verify failure** — FAIL (`ModuleNotFoundError`)

- [ ] **Step 8: Implement `app/platform_/security/beat.py`**

`class ScanToolFailed(Exception)`. `async def _scan_python() -> dict` runs `subprocess.run(["pip-audit", "--format=json"], capture_output=True, text=True)` (add `# noqa: S603, S607` — fixed-argument-list subprocess call, not attacker-controlled), raises `ScanToolFailed` on non-zero returncode, else parses JSON and flattens `dependencies[].vulns` into a `findings` list (`package`, `installed_version`, `fix_versions`, `advisory_id` from `vulns[].id`, `description`) and returns `{"vulnerability_count": N, "findings": [...]}`. `@celery_app.task(name="app.platform_.security.beat.scan_dependencies")` wrapping an `asyncio.run(...)` of an async function that opens a platform session (mirror `app/core/observability/beat.py`'s simple single-run style, not the exports beat's per-tenant-schema loop — this is platform-scoped, no schema iteration), calls `_scan_python()`, and on success calls `SecurityService(session).record_scan(ecosystem="python", tool="pip-audit", ...)`; on `ScanToolFailed`, logs via `structlog` at `.exception(...)` level and does **not** write a row (Review Focus: a crash must not record a false clean scan).

- [ ] **Step 9: Run beat tests to verify they pass** — PASS

- [ ] **Step 10: Register the beat** — add `"app.platform_.security.beat"` to `celery_app.py`'s `include=[...]` list, and a `"scan-dependencies"` entry to `beat_schedule` with `"schedule": crontab(hour=3, minute=0)` (daily, off-peak, distinct from the existing 02:00 export-expiry slot).

- [ ] **Step 11: Run lint + mypy** — `make lint && make mypy` — clean

- [ ] **Step 12: Commit**

```bash
git add app/platform_/security/schemas.py app/platform_/security/service.py app/platform_/security/beat.py app/workers/celery_app.py tests/platform_/security/test_service.py tests/platform_/security/test_beat.py
git commit -m "feat(security): SecurityService + daily scan_dependencies beat"
```

---

## Task 5: Security API router

**Files:**
- Create: `app/platform_/security/api.py`
- Modify: `app/main.py` (import + `include_router`)
- Modify: `tests/platform_/security/conftest.py` (add a `client` fixture + `_create_platform_user`/`_hdr` helpers — see note below)
- Test: `tests/platform_/security/test_api.py`

**Interfaces:**
- Consumes: `SecurityService` (Task 4), `CurrentSupport`/`CurrentAdmin` (`app.platform_.auth`), `get_platform_session` (`app.core.db`).
- Produces: `router = APIRouter(prefix="/platform/security", tags=["platform-security"])` with the five endpoints from the spec §6 table.

**Fixture note:** `tests/platform_/ops/test_api.py` establishes the real pattern for platform-role-gated API tests in this repo: one generic `client` fixture (overrides `get_platform_session` to the test engine) plus a `_create_platform_user(factory, *, role) -> PlatformUser` helper and a `_hdr(actor_id) -> {"X-Platform-Actor-ID": str(actor_id)}` helper — the role is baked into the created user row, not into separate named client fixtures, and the header is passed per-request. (`CurrentSupport`/`CurrentAdmin` work fine under the suite's stub auth mode — they wrap whichever base dependency is active and check the resolved user's `.role` column, so this isn't another JWT-only gap like Task 6's.) Extend the `tests/platform_/security/conftest.py` from Task 3 with this `client` fixture and these two helpers (Task 3's version only has `platform_user_id`) — do not invent `support_client`/`admin_client`/`client_no_auth` fixtures; use `client` + `_hdr(user.id)` per request, with `role="support"` or `role="admin"` passed to `_create_platform_user` per test.

- [ ] **Step 1: Write the failing API tests** in `tests/platform_/security/test_api.py`, using the `client` fixture and `_create_platform_user`/`_hdr` helpers:

```python
async def test_get_dependencies_requires_auth(client):
    r = await client.get("/platform/security/dependencies")
    assert r.status_code == 401

async def test_get_dependencies_returns_latest_scan(test_engine, client):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    # seed a DependencyScanResult row directly via factory, then...
    r = await client.get("/platform/security/dependencies", headers=_hdr(support.id))
    assert r.status_code == 200
    assert r.json()[0]["ecosystem"] == "python"

async def test_create_incident_requires_admin_not_support(test_engine, client):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    r = await client.post("/platform/security/incidents", headers=_hdr(support.id), json={
        "title": "t", "severity": "low", "description": "d", "detected_at": "2026-01-01T00:00:00Z",
    })
    assert r.status_code == 403

async def test_admin_can_create_incident(test_engine, client):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    r = await client.post("/platform/security/incidents", headers=_hdr(admin.id), json={
        "title": "t", "severity": "high", "description": "d", "detected_at": "2026-01-01T00:00:00Z",
    })
    assert r.status_code == 201
    assert r.json()["status"] == "open"

async def test_get_unknown_incident_returns_404(test_engine, client):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    support = await _create_platform_user(factory, role="support")
    r = await client.get(f"/platform/security/incidents/{uuid.uuid4()}", headers=_hdr(support.id))
    assert r.status_code == 404

async def test_admin_patch_updates_status(test_engine, client):
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    admin = await _create_platform_user(factory, role="admin")
    created = (await client.post("/platform/security/incidents", headers=_hdr(admin.id), json={
        "title": "t", "severity": "low", "description": "d", "detected_at": "2026-01-01T00:00:00Z",
    })).json()
    r = await client.patch(
        f"/platform/security/incidents/{created['id']}", headers=_hdr(admin.id), json={"status": "resolved"}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "resolved"
```

- [ ] **Step 2: Run to verify failure** — FAIL (404s, module not found)

- [ ] **Step 3: Implement `app/platform_/security/api.py`** per spec §6, mirroring `app/platform_/ops/api.py`'s shape (`PlatformSession = Annotated[AsyncSession, Depends(get_platform_session)]`, thin handlers delegating to `SecurityService`).

- [ ] **Step 4: Wire into `app/main.py`** — import `router as security_router` from `app.platform_.security.api`, `app.include_router(security_router)` alongside the existing `ops_router` inclusion.

- [ ] **Step 5: Run tests to verify they pass** — PASS

- [ ] **Step 6: Run lint + mypy** — clean

- [ ] **Step 7: Commit**

```bash
git add app/platform_/security/api.py app/main.py tests/platform_/security/test_api.py tests/platform_/security/conftest.py
git commit -m "feat(security): /platform/security API (dependency scans read, incident CRUD)"
```

---

## Task 6: Isolation tests — JWT-audience gaps + member self-service access

**⚠️ Revised during preflight scan (see ledger) — this task originally planned
live-HTTP JWT-audience tests through the running app. That's not possible:
`tests/conftest.py` sets `PLATFORM_AUTH_MODE=stub`/`TENANT_AUTH_MODE=stub`/
`MEMBER_AUTH_MODE=stub` via `os.environ` **before any module imports**, and
`app/modules/iam/dependencies.py` binds `CurrentTenantUser` to the stub
variant **at module import time** (its own docstring: "Test safety:
tests/conftest.py sets ... so the binding resolves to the stub in all
existing tests"). A live HTTP request in this suite can never reach the JWT
dependency, no matter what Bearer token it carries. `aud`-mismatch testing
already has an established pattern that works around this —
`tests/modules/iam/test_dependencies.py` calls `get_current_tenant_user_jwt`
directly as a unit, with a real RSA keypair and a real signed token, bypassing
the app's dependency-injection wiring entirely. This task extends that file
rather than duplicating it in a new one.**

**Files:**
- Modify: `tests/modules/iam/test_dependencies.py` (fill real gaps — see below)
- Create: `tests/security/__init__.py`
- Create: `tests/security/test_cross_tenant_isolation.py`
- Create: `tests/security/conftest.py` (shared tenant/member seeding helpers, stub-header style)

**Interfaces:**
- Consumes (unit-level, Task 6a): `get_current_platform_user_jwt`, `get_current_tenant_user_jwt`, `get_current_member_jwt` (all `app.modules.iam.dependencies`), the existing `rsa_keypair` fixture and `_make_tenant_token`/`_make_mock_key_service`/`_credentials`/`_mock_request` helpers already in `test_dependencies.py`.
- Consumes (live-HTTP, Task 6b): existing member routes, the `X-Tenant-Actor-ID`/`X-Member-Actor-ID`/`X-Tenant-Slug` stub-auth headers (`app/modules/iam/dependencies.py`'s `get_current_tenant_user_stub`/`get_current_member_stub`), `test_engine` (top-level `tests/conftest.py`).
- Produces: `tests/security/conftest.py` helpers `async def _seed_tenant(engine: AsyncEngine) -> TenantInfo` (dataclass: `id`, `slug`, `schema`) and `async def _seed_member(engine: AsyncEngine, schema: str, *, email: str) -> uuid.UUID`, and `async def _client() -> AsyncClient` (mirrors `tests/core/rate_limit/test_middleware.py`'s `_client()` helper) — reusable by Task 7. No JWT-minting helpers needed here; stub mode only needs headers.

**Part A — fill the real JWT-dependency gaps** (`tests/modules/iam/test_dependencies.py`). The file currently has 5 tests: platform valid/garbage-token/revoked-session, tenant valid-token/wrong-audience. Missing, and worth adding because they're exactly what a pentester would try first:
- `test_platform_jwt_dep_raises_401_for_wrong_audience` — mirror `test_tenant_jwt_dep_raises_401_for_wrong_audience`'s shape, but for the platform dependency (a token minted with a non-`"platform"` audience, e.g. `"tenant:some-slug"`, presented to `get_current_platform_user_jwt`) → 401.
- `test_tenant_jwt_dep_raises_401_for_revoked_session` — mirror `test_platform_jwt_dep_raises_401_for_revoked_session`'s shape (mocked `SessionService.get_by_session_id` returning a revoked/absent row), but for `get_current_tenant_user_jwt`.
- A full member-dependency block, mirroring the platform/tenant sections' three-test shape exactly (`get_current_member_jwt`'s signature is `credentials`, `tenant_db`, `platform_db`, `request` — same shape as the tenant one; read it in `app/modules/iam/dependencies.py` before writing the mocks): `test_member_jwt_dep_returns_user_for_valid_token`, `test_member_jwt_dep_raises_401_for_wrong_audience` (a `tenant:<slug>`-audience token presented where `member:<slug>` is expected), `test_member_jwt_dep_raises_401_for_garbage_token`.

- [ ] **Step 1: Write the 5 failing tests above**, in the same file, same section style (`# ── get_current_member_jwt implementation ──` comment banner matching the existing two sections).

- [ ] **Step 2: Run to verify failure** — `pytest tests/modules/iam/test_dependencies.py -v` — the 2 new platform/tenant cases and 3 new member cases FAIL or error (member block likely `NameError`/`ImportError` if `get_current_member_jwt` isn't yet imported in the test file — add the import).

- [ ] **Step 3: Confirm/fix** — these test real existing code; a failure here is either a missing import (fix it) or a genuine dependency bug (stop and report, per spec §10's intent — this phase is verification, not new logic).

- [ ] **Step 4: Run to verify all 10 tests in the file pass** — PASS

- [ ] **Step 5: Commit Part A**

```bash
git add tests/modules/iam/test_dependencies.py
git commit -m "test(security): fill JWT-dependency audience/revocation gaps (platform/tenant/member)"
```

**Part B — member self-service cross-member isolation**, live HTTP through the stub-mode app (this part needed no rescoping — stub auth doesn't involve JWT at all, so it works exactly as originally planned):

- [ ] **Step 6: Write `tests/security/conftest.py`** — `_seed_tenant`/`_seed_member`/`_client` per the Interfaces above, adapting the tenant-creation block from `tests/platform_/billing/test_api_me.py::test_get_my_invoice_404_for_other_tenant` (direct `Tenant` row insert, not the provisioning workflow) and a members-table insert mirroring `scripts/seed_member_portal_demo.py`'s `_seed_extra_members` shape (minimal columns: `id`, `member_number`, `full_name`, `status='active'`, `portal_enabled=true`, `email`).

- [ ] **Step 7: Write the failing tests** in `tests/security/test_cross_tenant_isolation.py`:

```python
@pytest.mark.anyio
async def test_member_cannot_read_another_members_savings(test_engine):
    """A member's stub-auth header scopes /member/savings to that header's
    actor id; there is no id parameter to manipulate, so this proves the
    route never leaks another member's rows."""
    tenant_a = await _seed_tenant(test_engine)
    member_1 = await _seed_member(test_engine, tenant_a.schema, email="m1@test.example")
    member_2 = await _seed_member(test_engine, tenant_a.schema, email="m2@test.example")
    async with _make_tenant_db_override(test_engine, tenant_a.schema), await _client() as c:
        r = await c.get("/member/savings", headers={
            "X-Member-Actor-ID": str(member_1), "X-Tenant-Slug": tenant_a.slug,
        })
    assert r.status_code == 200
    assert all(acct["member_id"] == str(member_1) for acct in r.json())
```

(`_make_tenant_db_override` is a small local context manager setting/clearing `app.dependency_overrides[get_tenant_session]` to the test engine, mirroring `me_client`'s pattern in `test_api_me.py`.)

Remaining cases (same fixtures/pattern):
- `test_member_cannot_download_another_members_export` — 404 (cross-member export download; dedupes the Phase 8 contract).
- For each of `/member/shares`, `/member/loans`, `/member/fees`: a same-shape scoped-to-caller assertion.

- [ ] **Step 8: Run to verify failure** — FAIL

- [ ] **Step 9: Implement each helper/assertion** — no new application code.

- [ ] **Step 10: Run to verify they pass** — PASS. A failure here is a **real isolation bug** — stop and report rather than loosening the test.

- [ ] **Step 11: Commit Part B**

```bash
git add tests/security/
git commit -m "test(security): member self-service cross-member isolation suite"
```

---

## Task 7: Isolation tests — billing, search, notifications, approvals, impersonation

**Files:**
- Modify: `tests/security/test_cross_tenant_isolation.py` (append)

**Interfaces:**
- Consumes: Task 6 Part B's `_seed_tenant`/`_seed_member`/`_client` helpers (`tests/security/conftest.py`). Also imports the existing `me_client` fixture directly from `tests.platform_.billing.test_api_me` (pytest fixtures are importable across modules: `from tests.platform_.billing.test_api_me import me_client` makes it usable here too — don't reimplement it).

Covers the remainder of spec §10. Same pattern as Task 6 Part B — one worked example, the rest as same-shape named cases:

```python
from tests.platform_.billing.test_api_me import me_client  # noqa: F401 — re-exported fixture

@pytest.mark.anyio
async def test_billing_me_404_for_other_tenants_invoice(test_engine, me_client):
    """Mirrors tests/platform_/billing/test_api_me.py::test_get_my_invoice_404_for_other_tenant
    — re-asserted here as part of the canonical isolation suite per the spec's
    §14 contract (new cross-tenant surfaces add a case here, not just in
    their own module's tests)."""
    ...
```

- `test_operator_search_never_returns_foreign_tenant_documents` — seed members in tenant A and B, search as tenant A's operator with a broad query, assert no tenant-B ids in results.
- `test_search_types_param_cannot_cross_audience` — operator search with `?types=tenants` (a platform-only entity type) → the foreign type is silently dropped, not honored (per the search contract's `resolve_indices` allow-list).
- `test_notification_feed_cross_recipient_returns_404` — for each of `/notifications/me`, `/platform/notifications/me`, `/member/notifications/me`, attempt to mark another recipient's notification read → 404.
- `test_tenant_approvals_never_surface_platform_approval_requests` — create a platform-scoped approval request (e.g. via `tenant.cancel` or any `@approval_executor`-registered platform op), assert `GET /approvals` (tenant router) never includes it.
- `test_impersonation_shadow_tenant_user_invisible_in_listing` — mint an impersonation shadow `tenant_users` row (reuse whatever test helper `tests/platform_/impersonations/` already has for this), assert `GET /platform/tenants/{id}/users` never includes it (`impersonation_id IS NULL` filter).

- [ ] **Step 1: Write the failing tests** (append to the same file from Task 6) — the worked example plus the four bullets above as named test functions.

- [ ] **Step 2: Run to verify failure** — FAIL

- [ ] **Step 3: Confirm each assertion against existing endpoints** — same as Task 6, no new app code.

- [ ] **Step 4: Run to verify they pass** — PASS (again: a failure here is a real bug, not a test to loosen)

- [ ] **Step 5: Run the full isolation suite together**

Run: `pytest tests/security/ -v`
Expected: all pass (likely 15–20+ cases across Tasks 6+7, comfortably past the roadmap's "~30" once sub-cases in the grouped tests are counted individually).

- [ ] **Step 6: Commit**

```bash
git add tests/security/test_cross_tenant_isolation.py
git commit -m "test(security): cross-tenant/cross-member/cross-audience isolation suite (part 2)"
```

---

## Task 8: Portal — `@sacco/schemas` + `api-client` security resource

**Files:**
- Create: `admin/packages/schemas/src/security.ts`
- Modify: `admin/packages/schemas/src/index.ts` (export)
- Create: `admin/packages/api-client/src/resources/security.ts`
- Modify: `admin/packages/api-client/src/resources/index.ts` (export)
- Modify: `admin/packages/api-client/src/query-keys.ts` (add security query keys)
- Modify: `admin/apps/portal/src/auth/permissions.ts` (add the three permission strings)
- Test: `admin/packages/schemas/src/__tests__/security.test.ts`

**Interfaces:**
- Produces: `DependencyScan`, `SecurityIncident`, `SecurityIncidentCreate`/`securityIncidentCreateSchema` (zod) types; `security(api: FetchClient)` resource function with `listDependencyScans()`, `listIncidents(query?)`, `getIncident(id)`, `createIncident(body)`, `updateIncident(id, body)`.

- [ ] **Step 1: Write the failing schema test** in `admin/packages/schemas/src/__tests__/security.test.ts`, mirroring `exports.test.ts`'s style — valid-input-passes / invalid-severity-rejected / `detected_at` required cases for `securityIncidentCreateSchema`.

- [ ] **Step 2: Run to verify failure** — `pnpm --filter @sacco/schemas test` — FAIL

- [ ] **Step 3: Implement `admin/packages/schemas/src/security.ts`**, mirroring `exports.ts`'s shape: `SECURITY_INCIDENT_SEVERITIES`/`SECURITY_INCIDENT_STATUSES` as `as const` tuples matching the backend's check-constraint values, `securityIncidentCreateSchema` (zod), `DependencyScan`/`SecurityIncident` plain interfaces matching the backend `*Out` schemas field-for-field.

- [ ] **Step 4: Run to verify tests pass** — PASS

- [ ] **Step 5: Implement `admin/packages/api-client/src/resources/security.ts`**, mirroring `resources/exports.ts`'s shape (thin `api.GET`/`api.POST`/`api.PATCH` wrappers, `as never` casts matching the existing convention since the OpenAPI types aren't regenerated as part of this plan).

- [ ] **Step 6: Add the three permission strings** to `PERMISSION_MIN_ROLE` in `admin/apps/portal/src/auth/permissions.ts` per the Global Constraints.

- [ ] **Step 7: Run portal-wide typecheck**

Run: `pnpm --filter @sacco/schemas --filter @sacco/api-client --filter @sacco/portal typecheck`
Expected: clean

- [ ] **Step 8: Commit**

```bash
git add admin/packages/schemas/src/security.ts admin/packages/schemas/src/index.ts admin/packages/schemas/src/__tests__/security.test.ts admin/packages/api-client/src/resources/security.ts admin/packages/api-client/src/resources/index.ts admin/packages/api-client/src/query-keys.ts admin/apps/portal/src/auth/permissions.ts
git commit -m "feat(portal): security schemas, api-client resource, permission strings"
```

---

## Task 9: Portal — Dependency scans section on `/platform/settings/security`

**Files:**
- Modify: `admin/apps/portal/app/platform/(authed)/settings/security/page.tsx`
- Create: `admin/apps/portal/app/platform/(authed)/settings/security/_components/DependencyScansSection.tsx`
- Test: `admin/apps/portal/src/__tests__/security/dependency-scans-section.test.tsx` (or the project's established component-test location/convention — check an existing `_components` test for the exact path pattern before creating)

**Interfaces:**
- Consumes: `security(api).listDependencyScans()` from Task 8.

- [ ] **Step 1: Write the failing component test** asserting: the section renders the latest Python `vulnerability_count` via `<Count>`; it renders each finding's `description` as plain text (via `{description}` JSX interpolation, never `dangerouslySetInnerHTML`) — this is the Review Focus item, so the test should include a fixture finding whose description contains an HTML-looking string (e.g. `"<img src=x onerror=alert(1)>"`) and assert the rendered output does **not** produce an actual `<img>` element, only escaped text; a plain external link to the GitHub Actions runs page is present (static href, not fetched).

- [ ] **Step 2: Run to verify failure** — FAIL

- [ ] **Step 3: Implement `DependencyScansSection.tsx`** — a server component (fetches via the typed client, per contract M — no client-side fetching for initial render) rendering: latest count (`<Count>`), a `<DataTable>` of scan history (`scanned_at`, `vulnerability_count`), and the static external link. Plain JSX text interpolation for any finding text shown — never `dangerouslySetInnerHTML`.

- [ ] **Step 4: Wire into `page.tsx`** — add `<DependencyScansSection />` below the existing `<JwtKeysTable>`.

- [ ] **Step 5: Run tests to verify they pass** — PASS

- [ ] **Step 6: Run portal typecheck + lint**

Run: `pnpm --filter @sacco/portal typecheck && pnpm --filter @sacco/portal lint`
Expected: clean

- [ ] **Step 7: Commit**

```bash
git add "admin/apps/portal/app/platform/(authed)/settings/security/"
git commit -m "feat(portal): dependency-scan visibility section on platform security settings"
```

---

## Task 10: Portal — Security incidents page

**Files:**
- Create: `admin/apps/portal/app/platform/(authed)/security/incidents/page.tsx`
- Create: `admin/apps/portal/app/platform/(authed)/security/incidents/[id]/page.tsx`
- Create: `admin/apps/portal/app/platform/(authed)/security/incidents/_components/IncidentsTable.tsx`
- Create: `admin/apps/portal/app/platform/(authed)/security/incidents/_components/CreateIncidentForm.tsx`
- Modify: `admin/apps/portal/src/components/shell/nav-config.tsx` (new nav entry under "Monitoring", using the already-imported `ShieldCheck` icon or a distinct one — e.g. `AlertTriangle` if not already imported, added to the icon import list)
- Modify: `admin/packages/ui/src/components/StatusBadge/status-maps.ts` (`security_incident` entity + `SECURITY_INCIDENT_STATUS` map)
- Test: `admin/packages/ui/src/components/StatusBadge/status-maps.test.ts` (extend with the new entry, per the existing test's pattern)

**Interfaces:**
- Consumes: Task 8's `security()` resource.

- [ ] **Step 1: Write the failing status-maps test** — assert `STATUS_MAPS.security_incident.open` resolves to the expected `{variant, label}`.

- [ ] **Step 2: Run to verify failure** — FAIL

- [ ] **Step 3: Add `"security_incident"` to `StatusEntity`** union and a `SECURITY_INCIDENT_STATUS: StatusMap` with the four statuses (`open`/`investigating`/`resolved`/`closed`), registered in the maps lookup object, mirroring `MEMBER_EXPORT_STATUS`'s placement.

- [ ] **Step 4: Run to verify it passes** — PASS

- [ ] **Step 5: Implement `IncidentsTable.tsx`** — `<DataTable>` per contract T (server-side pagination/filter by `?f_status=`), columns: title, severity, `<StatusBadge entity="security_incident" status={...} />`, detected_at (`<FormattedDate>`).

- [ ] **Step 6: Implement `CreateIncidentForm.tsx`** — `<FormField>`-based form per contract U (title, severity select, description, detected_at via `<DateInput>`), gated on `platform.security.incidents.write` (hidden/disabled for support-only users).

- [ ] **Step 7: Implement `page.tsx` (list) and `[id]/page.tsx` (detail + inline status-update form)** — server components fetching via the typed client (contract M).

- [ ] **Step 8: Add the nav entry** to `nav-config.tsx`'s "Monitoring" group: `{ label: "Security Incidents", href: "/platform/security/incidents", icon: <icon>, permission: "platform.security.incidents.read" }`.

- [ ] **Step 9: Run portal typecheck + lint + the full portal test suite**

Run: `pnpm --filter @sacco/portal typecheck && pnpm --filter @sacco/portal lint && pnpm --filter @sacco/ui test`
Expected: clean

- [ ] **Step 10: Commit**

```bash
git add "admin/apps/portal/app/platform/(authed)/security/" admin/apps/portal/src/components/shell/nav-config.tsx admin/packages/ui/src/components/StatusBadge/
git commit -m "feat(portal): security incidents log page"
```

---

## Task 11: Security documents + CLAUDE.md contracts

**Files:**
- Create: `docs/security/threat-model.md`
- Create: `docs/security/secrets-management.md`
- Create: `docs/security/incident-response-plan.md`
- Create: `docs/security/launch-readiness-review.md`
- Modify: `CLAUDE.md` (append "Security module contracts (Phase 9 — do not violate)" section; update the roadmap table's Phase 9 row)

**Interfaces:**
- None — pure documentation, no code dependency on prior tasks beyond describing what they built.

- [ ] **Step 1: Write `docs/security/threat-model.md`** — STRIDE (Spoofing/Tampering/Repudiation/Information disclosure/Denial of service/Elevation of privilege) applied per bounded context, per spec §12. One table row set per context (`core`, `platform_`, `iam`, `ledger`, `members`, `shares`, `savings`, `fees`, `credit`, `reporting`, `billing`, `exports`, `search`, `rate_limit`, `offboarding`, `impersonation`) — for each, the real mitigation already in place (cite the specific CLAUDE.md contract or code path), not a generic placeholder.

- [ ] **Step 2: Write `docs/security/secrets-management.md`** — current-state inventory (every secret the app actually reads today: `JWT_KEK`, `DATABASE_URL` credentials, `LOGFIRE_TOKEN`, SMTP/notification provider keys if any, `.env`/`.env.staging` as the storage mechanism per `docs/deployment/hetzner-staging-runbook.md`) + a manual rotation procedure for each. Explicitly state real vendor-based secrets management (Vault/AWS/GCP) is a pre-launch TODO per spec §2.

- [ ] **Step 3: Write `docs/security/incident-response-plan.md`** — detection → containment → eradication → recovery → lessons-learned, referencing the new `/platform/security/incidents` log as the system of record, an escalation path, and a note that the tabletop exercise validating this plan is the external TODO (spec §2).

- [ ] **Step 4: Write `docs/security/launch-readiness-review.md`** — go/no-go checklist template with explicit open checkboxes for: external pentest complete, tabletop exercise run, secrets-vendor provisioned, field-level encryption decision made, CI gates flipped from report-only to blocking (referencing Task 2's current non-blocking state).

- [ ] **Step 5: Append the CLAUDE.md contracts section** per spec §14 (exact content already drafted there — copy it in, adjusting only for anything that changed during implementation), and update the roadmap table's Phase 9 "Status" cell from "Not started" to a note that the internal-engineering slice is done with the external items tracked in `launch-readiness-review.md` (don't mark it flatly "Done" — the external pieces are real, open work).

- [ ] **Step 6: Run `make lint && make mypy && make test-fast T=tests/core/security/ T=tests/platform_/security/ T=tests/security/`** one final time across everything this plan touched.

- [ ] **Step 7: Commit**

```bash
git add docs/security/ CLAUDE.md
git commit -m "docs(security): threat model, secrets/incident-response/launch-readiness docs, CLAUDE.md contracts"
```
