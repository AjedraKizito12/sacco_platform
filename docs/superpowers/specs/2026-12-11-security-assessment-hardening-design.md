# Phase 9 — External Security Assessment & Launch Hardening — Design Spec

- **Date:** 2026-12-11
- **Phase:** 9 of the SaaS launch roadmap (public-launch blocker; final roadmap phase)
- **Status:** Approved design, pending implementation plan

## 1. Business Objective

A financial platform should not go live without having explicitly verified
its own tenant-isolation and auth guarantees, hardened its HTTP surface, and
put dependency-vulnerability visibility and incident-response process in
place. The roadmap's Phase 9 (`docs/superpowers/plans/saas-launch-roadmap.md`,
§Phase 9) bundles this engineering work together with an **external pentest
engagement** and a **live tabletop incident-response exercise**. Those two
are organizational/contractual actions a coding agent cannot perform.

## 2. Scope

**In scope (this spec, "internal engineering slice")**
- A cross-tenant/cross-member isolation test suite that proves the
  isolation contracts already documented across CLAUDE.md actually hold.
- Security-headers middleware (HSTS, X-Frame-Options, X-Content-Type-Options,
  Permissions-Policy, CSP) applied to every API response.
- CI dependency scanning: `pip-audit` (Python) + `pnpm audit` (admin portal)
  + GitHub's `dependency-review-action`, on push/PR and a daily schedule.
- A daily `scan_dependencies` beat that persists scan results so the admin
  portal can show live vulnerability counts without touching CI artifacts
  or the GitHub API.
- A manually-maintained security incident log (`/platform/security/incidents`)
  and a read-only dependency-scan view (`/platform/security/dependencies`)
  in the admin portal.
- Written documents: threat model (STRIDE per bounded context),
  secrets-management **procedure** (not a deployed vault — see deviation
  below), incident-response playbook, launch-readiness-review template.

**Explicitly out of scope — tracked as TODOs, not built here**
- Booking/running the external penetration test itself. (Internal work
  produces the isolation test suite and hardening the pentester will need
  anyway; the engagement itself is a procurement action.)
- Running the live tabletop incident-response exercise. (The playbook
  document is produced; running it with humans is a scheduled meeting.)
- Provisioning a real secrets-management vendor (Vault / AWS Secrets
  Manager / GCP Secret Manager). The roadmap itself leaves this
  "(depending on choice)" — no cloud provider is in use today (the only
  real deployment is a single Hetzner VPS via Docker Compose, per
  `docs/deployment/hetzner-staging-runbook.md`). This spec produces a
  **documented rotation procedure** against the current reality (secrets in
  `.env` / compose env vars) rather than standing up infrastructure that
  doesn't fit the current deployment model.
- Field-level encryption for `members.national_id_number` /
  `id_document_number` — the roadmap itself marks this "decision depends on
  pentest findings." Genuinely can't be decided before a pentest exists.
- `rotate_jwt_kek` as an automated job — the roadmap marks it "manual
  (procedure documented; runbook only)"; this spec writes that runbook,
  doesn't automate it.

A `docs/security/launch-readiness-review.md` **template** is produced with
the external-dependency items pre-populated as explicit open checklist
items (not silently dropped).

## 3. Deliberate deviations from the roadmap

1. **`pnpm audit`, not `npm audit`.** The admin portal is a pnpm workspace
   (`admin/package.json` pins `packageManager: pnpm@9.12.0`); there is no
   npm lockfile to audit.
2. **New module is `app/platform_/security/`, not scattered across
   modules.** Dependency-scan results and the incident log are platform-wide
   concerns, not tenant data — same reasoning Phase 4 used for
   `app/platform_/ops/` (backup telemetry). Mirrored module shape:
   `models.py` / `schemas.py` / `service.py` / `api.py`.
3. **No manual "trigger scan now" endpoint**, unlike the Phase 4 backups
   "Verify now" button. The daily beat is sufficient for a dependency
   scan (unlike a restore drill, there's no reason an operator would need
   it on-demand), so this spec doesn't build one — avoids scope creep the
   roadmap didn't actually ask for.
4. **CSP is not `default-src 'none'` outright.** The existing WeasyPrint
   Jinja templates (`member_statement.html`, `invoice.html`, etc.) use
   inline `<style>` blocks, and `GET /member/statement?format=html` serves
   that same template as a direct browser response (member contracts,
   `app/modules/reporting/`). Rewriting five templates to external
   stylesheets is out of scope for a hardening pass, so the policy is
   `default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none';
   base-uri 'none'` — scoped to the one real need, not a blanket rule.
5. **`/docs`, `/redoc`, `/openapi.json` are disabled when
   `app_env == "production"`** (`docs_url=None` etc. in `app/main.py`),
   matching the existing pattern of production-only guards elsewhere
   (stub auth modes, debug toggles). In development, the security-headers
   middleware skips CSP specifically on those three paths so Swagger UI's
   CDN assets still load locally; the other headers still apply.
6. **`pip-audit` is a base dependency, not dev-only.** The Dockerfile's
   runtime image (`pip install --prefix=/install .`, base deps only — no
   `.[dev]` extras) is what the `worker`/`beat` services actually run
   (`docker-compose.staging.yml`: both point at `image: sacco-api:staging`,
   same image as `api`). `scan_dependencies` runs inside that image, so
   `pip-audit` has to be installed at runtime, same place `openpyxl`
   actually lives (`pyproject.toml`'s base `dependencies`, confirmed by
   reading it — not `[project.optional-dependencies].dev` as an earlier
   draft of this doc said).
7. **`pnpm audit` never runs inside the Python backend image, and its
   results are never mirrored into Postgres.** The `worker`/`beat`
   containers are the plain Python image — no Node/pnpm toolchain, and
   adding one just to shell out to `pnpm audit` once a day is a real
   addition to the "Tech stack FIXED" backend for a visibility feature,
   not a functional need. `pnpm audit` already runs where Node already
   lives — the CI workflow's `portal-audit` job — and GitHub's own Actions
   UI is already a perfectly good viewer for it. So: the npm ecosystem is
   **CI-only**, not persisted. `dependency_scan_results` only ever gets
   rows for `ecosystem='python'`; the portal page links out to the latest
   `security-scan.yml` run for the npm/portal side rather than trying to
   render it inline.
8. **No severity breakdown for Python findings.** Running `pip-audit
   --format=json` against this project confirms its output carries no
   severity/CVSS field at all — just vulnerability id (PYSEC/CVE/GHSA),
   fix versions, and description (and incidentally surfaced two real,
   currently-unpatched CVEs in `aiohttp==3.11.10`, fixed in `3.13.4` — a
   live finding, not a hypothetical). There is also no `pip-audit`
   `--severity` flag; `-S`/`--strict` (which an earlier draft of this doc
   misread as a severity filter) means "fail if dependency *collection*
   fails," unrelated to vulnerability severity. So `dependency_scan_results`
   drops the `critical/high/medium/low_count` columns — only
   `vulnerability_count` + the raw `findings` jsonb are populated.
9. **CI dependency scanning is report-only (non-blocking) for both
   ecosystems, at least initially.** Running both tools for real against
   this repo today found 2 unpatched CVEs (Python, `aiohttp`) and 57
   high + 9 critical findings (npm, almost entirely transitive dev-tooling —
   vite/webpack/storybook/sharp chains in the admin workspace). A
   hard-fail-on-high/critical gate, as an earlier draft of this doc
   proposed, would make Phase 9's own CI red on day one. `security-scan.yml`
   reports findings (job summary + uploaded artifact) but always exits 0;
   turning it into a real gate is a follow-up once the current findings are
   triaged — consistent with the roadmap's own "CI scanning catches; weekly
   triage" framing, and keeps the already-known CI-environment fragility
   (the Lint-job billing lock) from compounding with a second broken gate.

## 4. Architecture

No new runtime data flow beyond two straightforward pieces — this phase
audits and hardens what exists, as the roadmap itself says.

```
Every HTTP response
        │
SecurityHeadersMiddleware (outermost of all registered middleware)
        │  sets HSTS/X-Frame-Options/X-Content-Type-Options/
        │  Permissions-Policy/CSP unconditionally; CSP skipped on
        │  /docs, /redoc, /openapi.json in development only
        ▼
request_id_middleware → RateLimitMiddleware → CORSMiddleware → routing
```

```
scan_dependencies beat (daily)
        │  subprocess: pip-audit --format json  (python ecosystem)
        │  subprocess: pnpm audit --json         (admin/ workspace)
        ▼
platform.dependency_scan_results (one row per ecosystem per run)
        ▼
GET /platform/security/dependencies  (CurrentSupport)  →  portal page
```

```
Operator (CurrentAdmin) manually logs an incident
        ▼
POST /platform/security/incidents
        ▼
platform.security_incidents
        ▼
GET /platform/security/incidents  (CurrentSupport)  →  portal page
```

## 5. Data model

Both tables are **platform schema** (`__table_args__ = {"schema":
"platform"}`), new migration `alembic/platform/versions/016_security.py`
(current platform head is `015`):

```
platform.dependency_scan_results
  id                 uuid  pk
  ecosystem          text  not null         -- 'python' only in v1 (see §3.7); column
                                             -- stays general in case npm is ever mirrored in
  tool               text  not null         -- 'pip-audit'
  vulnerability_count int  not null default 0
  findings           jsonb not null default '[]'::jsonb
                     -- [{package, installed_version, fix_versions, advisory_id, description}, ...]
                     -- no severity field — pip-audit's output doesn't carry one (see §3.8)
  scanned_at         timestamptz not null
  created_at         timestamptz not null default now()

  index ix_dependency_scan_results_ecosystem_scanned_at (ecosystem, scanned_at desc)

platform.security_incidents
  id                          uuid  pk
  title                       text  not null
  severity                    text  not null         -- 'low'|'medium'|'high'|'critical'
  status                      text  not null default 'open'
                              -- 'open'|'investigating'|'resolved'|'closed'
  description                 text  not null
  detected_at                 timestamptz not null
  resolved_at                 timestamptz
  created_by_platform_user_id uuid  not null references platform.platform_users(id)
  created_at                  timestamptz not null default now()
  updated_at                  timestamptz not null default now()
```

No tenant-schema changes in this phase (dependency scanning and the
incident log are platform-wide; the isolation tests exercise existing
tenant tables but add none).

## 6. API surface (`app/platform_/security/api.py`, prefix `/platform/security`)

| Method | Path | Purpose | Gate |
|---|---|---|---|
| GET | `/platform/security/dependencies` | Latest scan per ecosystem + paginated history | `CurrentSupport` (read-only; matches the rate-limits-page precedent) |
| GET | `/platform/security/incidents` | List incidents (`?status=`) | `CurrentSupport` |
| GET | `/platform/security/incidents/{id}` | Incident detail | `CurrentSupport` |
| POST | `/platform/security/incidents` | Log a new incident | `CurrentAdmin` |
| PATCH | `/platform/security/incidents/{id}` | Update status/description/`resolved_at` | `CurrentAdmin` |

No maker-checker on incident CRUD — recording/updating an incident-log
entry is documentation of a fact, not itself a risky state-changing
operation (same reasoning as KYC verify/unverify). It **does** use
`AuditableMixin` (unlike `backup_runs`/`member_exports`, which are pure
machine-written telemetry) — `security_incidents` is a human-maintained
record with meaningful status transitions (`open→investigating→resolved
→closed`) edited by `CurrentAdmin`, which is exactly what CLAUDE.md rule 8
("every sensitive operation writes to audit_log") is for.

## 7. Security headers middleware (`app/core/security/headers.py`)

```python
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = (
            "geolocation=(), camera=(), microphone=(), payment=()"
        )
        if settings.app_env == "production":
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        skip_csp = settings.app_env != "production" and request.url.path in (
            "/docs", "/redoc", "/openapi.json"
        )
        if not skip_csp:
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'"
            )
        return response
```

Registered in `app/main.py` **after** the `request_id_middleware` decorator
(i.e. last in source, making it the outermost layer in Starlette's
reverse-registration-order stack) — it must wrap every response including
a 429 from `RateLimitMiddleware` or a validation 422, not just the happy
path.

`app.main`'s `FastAPI(...)` constructor gains conditional
`docs_url=None, redoc_url=None, openapi_url=None` when
`settings.app_env == "production"`.

## 8. CI dependency scanning

New `pip-audit` **base** dependency (justified: no existing SCA tool in the
tree, same "named requirement, no existing tooling" reasoning Phase 8 used
for `openpyxl` — and like `openpyxl`, it has to be a base dep because the
runtime image needs it; see §3.6).

`.github/workflows/security-scan.yml`:
- Triggers: `push`, `pull_request`, and `schedule: cron (daily)`.
- Job `python-audit`: `pip-audit --format=json`, uploaded as a job artifact
  and summarized in the job summary. **Always exits 0** (report-only — see
  §3.9); it does not use `-S`/`--strict` (that flag means "fail if
  dependency collection itself fails," not a severity gate — pip-audit has
  no severity data to gate on, see §3.8).
- Job `portal-audit`: `pnpm audit --json` inside `admin/`, same
  artifact/summary treatment. Also always exits 0 for the same reason
  (confirmed running it today: 57 high + 9 critical pre-existing findings,
  almost all transitive dev-tooling — a hard gate would be red immediately).
- Job `dependency-review`: GitHub's `actions/dependency-review-action` on
  `pull_request` only (it needs a base/head diff) — this one **can** stay
  a real gate (it only flags *newly introduced* vulnerable dependencies in
  a PR's diff, so it doesn't inherit the pre-existing-findings problem).

Turning `python-audit`/`portal-audit` into real blocking gates is a
documented follow-up in the launch-readiness-review (§12), once the
findings above are triaged — not something this phase ships enabled.

## 9. `scan_dependencies` beat (`app/platform_/security/beat.py`)

Daily Celery beat, registered in `app/workers/celery_app.py`. Python-only
(see §3.7 for why npm isn't mirrored here):
- Runs `pip-audit --format=json` as a subprocess, parses `dependencies[].vulns`,
  upserts one `dependency_scan_results` row (`ecosystem='python'`,
  `vulnerability_count` = total findings across all packages, `findings`
  = the flattened list).
- This is the **only** writer of `dependency_scan_results`.

## 10. Cross-tenant/cross-member isolation test suite

`tests/security/test_cross_tenant_isolation.py` — a **verification** suite,
not new logic. Each test asserts a contract already stated somewhere in
CLAUDE.md actually holds, by attempting the forbidden access and asserting
the documented response code. Organized by bounded context, roughly:

- **Member self-service** (member contracts): member A's JWT cannot reach
  member B's savings/shares/loans/fees/statement/exports/KYC
  submissions — always 404, never 403 (no existence-leak).
- **Operator/tenant isolation**: a tenant-A operator JWT (`aud=tenant:A`)
  rejected against tenant-B's `X-Tenant-Slug`; a platform JWT (`aud=platform`)
  rejected on any tenant-scoped route and vice versa; a member JWT
  (`aud=member:A`) rejected on tenant-user-scoped routes.
- **Billing** (billing contracts): tenant A's `/billing/me/*` cannot reach
  tenant B's invoices/subscriptions by id-guessing → 404.
- **Search** (search contracts): operator search response never contains
  a foreign tenant's documents even when queried broadly; `types=` can only
  narrow within the caller's own audience, never cross into the other.
- **Notifications** (notifications contracts): cross-recipient access on
  any `/*/notifications/me*` endpoint → 404.
- **Approvals** (maker-checker): the tenant approvals router never
  surfaces `platform.approval_requests` rows and vice versa.
- **Impersonation**: shadow `tenant_users` rows (`impersonation_id IS NOT
  NULL`) never appear in any operator-facing listing.
- **Session revocation**: a revoked JTI is rejected regardless of which
  tenant/audience issued it originally.

This produces comfortably more than the roadmap's "~30" figure once each
bullet is split into its concrete test cases; exact count is a plan-level
detail, not a design-level one.

## 11. Portal surfaces (`admin/apps/portal`)

Extends the **existing** `/platform/settings/security` page (JWT keys
table) rather than inventing a new top-level area:
- A new "Dependency scans" section/tab on that page: latest Python
  `vulnerability_count` (`<Count>` primitive) + a `<DataTable>` history,
  plus a plain external link "View npm/portal scan results in GitHub
  Actions →" (`security-scan.yml`'s runs page) — npm results are CI-only,
  never mirrored into the app (§3.7).
- A new `/platform/security/incidents` page (list + detail + a
  `<FormField>`-based create/edit form), nav entry under "Monitoring"
  (alongside Audit Logs / Rate limits) — gated `security.read` /
  `security.write` permissions, following the existing
  `settings.read`/`operations.read` permission-string convention.
- Both pages are pure clients of the two new endpoints — no new portal
  business logic (contract A).

## 12. Documents produced (not code)

- `docs/security/threat-model.md` — STRIDE applied per bounded context
  (core, platform_, iam, ledger, members, shares, savings, fees, credit,
  reporting, billing, exports, search, rate_limit, offboarding,
  impersonation).
- `docs/security/secrets-management.md` — current-state inventory (what
  secrets exist, where they live today: `.env`/compose env vars) +
  documented manual rotation procedure. Explicitly notes real
  vendor-based secrets management is a pre-launch TODO, not implemented.
- `docs/security/incident-response-plan.md` — detection → containment →
  eradication → recovery → lessons-learned playbook, with a rotation
  schedule and escalation path, written for this team to actually run (the
  tabletop exercise that validates it is the external TODO).
- `docs/security/launch-readiness-review.md` — go/no-go checklist
  template, with the external-pentest and tabletop items listed as open
  checkboxes rather than silently omitted.

## 13. Testing

- **Security headers middleware**: unit tests asserting each header's
  exact value, the production-only HSTS gate, and the dev-only `/docs`
  CSP skip.
- **CI workflow**: not unit-testable; verified by observing a real run
  after the PR merges (same as the existing Lint workflow).
- **`scan_dependencies` beat**: unit tests with a stubbed subprocess
  (fixture `pip-audit --format=json` output) asserting the upsert shape
  (`vulnerability_count` + flattened `findings`).
- **Security API**: gating (`CurrentSupport` vs `CurrentAdmin`), incident
  CRUD shape, 404 on unknown incident id.
- **Isolation suite**: the large cross-tenant/cross-member matrix
  described in §10 — the centerpiece deliverable.

## 14. Contracts to add to CLAUDE.md (on completion)

A "Security module contracts (Phase 9 — do not violate)" section stating:
`scan_dependencies` beat is the only writer of `dependency_scan_results`
and is Python-only — npm/pnpm scanning stays CI-only and is never
mirrored into the app (adding a Node toolchain to the backend image to
change this requires a deliberate new decision, not a quiet addition);
`pip-audit` findings have no severity data, so `dependency_scan_results`
only tracks a raw count, never a severity breakdown, unless a future phase
adds a secondary CVSS lookup; incident CRUD has no maker-checker
(documentation, not a risky operation) but does use `AuditableMixin`;
`SecurityHeadersMiddleware` is the only place response security headers
are set and must stay outermost in the middleware stack; CSP is
intentionally not `default-src 'none'` everywhere (the `style-src
'unsafe-inline'` carve-out and why); `/docs`/`/redoc`/`/openapi.json` are
production-disabled; `security-scan.yml`'s `python-audit`/`portal-audit`
jobs are intentionally non-blocking until the pre-existing findings
discovered during this phase are triaged — do not silently flip them to
blocking without that triage happening first;
`tests/security/test_cross_tenant_isolation.py` is the canonical
isolation-regression suite — new cross-tenant/cross-member surfaces should
add a case here, not just in their own module's tests.
