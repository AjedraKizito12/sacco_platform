# SACCO Platform — Project Context

## What this is
A multi-tenant SACCO (Savings and Credit Cooperative) core banking platform.
Schema-per-tenant on PostgreSQL. Each tenant SACCO gets its own schema.

## Tech stack (FIXED — do not substitute)
- Python 3.11+, FastAPI, SQLAlchemy 2.0 async, Alembic
- PostgreSQL 16, Redis 7, RabbitMQ 3.12, Elasticsearch 8
- Celery (workers + beat), structlog, Pydantic v2
- Docker Compose for local dev
- pytest, pytest-asyncio, factory-boy
- ruff + mypy (strict) — non-negotiable

## Architectural rules (do not violate)
1. Modular monolith. Modules live under app/modules/<name>/.
2. Cross-module communication via service interfaces or domain events, NEVER direct model imports.
3. Every monetary state change posts a balanced double-entry journal in the same DB transaction.
4. Financial tables (journal_entries, journal_lines, savings_transactions, share_transactions, loan_repayments) are append-only. Reversals = new entries. Enforced by Postgres triggers that reject UPDATE/DELETE/TRUNCATE (`app/modules/ledger/append_only.py`, tenant migration 021; the test schema installs the same lock). Test cleanup gets past it only via `tests/ledger_lock.allow_ledger_cleanup`; app code never touches `session_replication_role` (a guard test enforces it). The deployed app runs as `sacco_app` (DML only, owns nothing, no UPDATE/DELETE/TRUNCATE on these tables), so it cannot disable the triggers — see "Database roles" below.
5. Money is stored as integer minor units or DECIMAL(19,4). NEVER float.
6. Multi-tenancy via Postgres schemas. Tenant resolved by middleware, applied via SET LOCAL search_path.
7. Maker-checker required for: loan approvals, transaction reversals, manual GL entries, fee waivers, member status changes.
8. Every sensitive operation writes to audit_log with before/after JSON.
9. Outbox pattern for events to RabbitMQ. Never publish directly from business code.
10. All product terms (interest rates, fees) are SNAPSHOTTED onto loans/accounts at creation. Never reference live config for historical records.

## Bounded contexts — implementation status (as of 2026-06-02)

All 10 core bounded contexts are **complete and on `main`**:

| # | Module | Status |
|---|--------|--------|
| 1 | **core** | Complete — tenancy, DB session, security, audit, outbox, maker-checker |
| 2 | **platform_** | Complete — tenant provisioning (async 202/poll), platform users, RS256 JWT auth |
| 3 | **iam** | Complete — tenant users, roles, platform + tenant auth, sessions, key rotation, password reset, lockout |
| 4 | **ledger** | Complete — chart of accounts, double-entry journal posting |
| 5 | **members** | Complete — lifecycle, KYC fields |
| 6 | **shares** | Complete — share capital |
| 7 | **savings** | Complete — products, accounts, manual transactions, lien-aware available balance |
| 8 | **fees** | Complete — membership/annual fees, assessment job, partial collection |
| 9 | **credit** | Complete — applications, loans, schedules, repayments, guarantors, write-off, payroll batches, restructuring, recovery |
| 10 | **reporting** | Complete — loan portfolio, income statement, savings statement, fee collection (beat tasks + PDF/HTML) |
| — | **billing** (platform_) | Complete — plans, subscriptions, invoices, payments, maker-checker executors, subscription gate, PDF, 4 beat tasks |

## Current scope

- All 10 bounded contexts shipped. Ruff/mypy clean. Every staff route names a permission with `needs(...)`.
- Manual transaction capture only (no payment gateway integrations yet — `OfflineProcessor` is the only live processor).
- No external compliance integrations, no mobile/USSD channels.
- Single currency per tenant (UGX default). Multi-currency columns exist; no logic keys off them yet.
- **Next work: SaaS launch phases** — see section below.

## SaaS launch roadmap

Full spec: `docs/superpowers/plans/saas-launch-roadmap.md`

| Phase | What | Effort | Gates | Status |
|-------|------|--------|-------|--------|
| 1 | Billing & Subscription Management | L — 3 wk | closed beta | **Done** |
| 2 | Admin / Back-Office Portal (Next.js) | XL — 6 wk | closed beta | **Done** |
| 3 | Notifications Framework (NullProvider initially) | M — 2 wk | closed beta, runs parallel to P2 | **Done** |
| 4 | Backups & Disaster Recovery (pgBackRest + PITR) | M — 2 wk | production launch | **Done** |
| 5 | Observability & Monitoring (Logfire) | L — 3 wk | production launch | **Done** |
| 6 | Rate Limiting & Abuse Protection | S — 1 wk | production launch (needs P5) | **Done** |
| 7 | Tenant Offboarding & Retention | M — 2 wk | public launch (needs P1, P3) | **Done** |
| 8 | Data Portability & Member Exports | M — 2 wk | public launch (needs P3) | **Done** |
| 9 | External Security Assessment & Hardening | L — 3 wk | public launch (needs P1,P2,P4,P6) | **Internal slice done** — external pentest, tabletop, secrets vendor, field-encryption decision and CI gate flips open in `docs/security/launch-readiness-review.md` |

Sequential total: ~24 weeks. Parallel (5-person team): ~16 weeks.

### Infrastructure

- **Staging deployment (Hetzner)** — **Done** (PR #75, on `main`, 2026-07-19).
  Single-VPS Docker Compose staging stack: `docker-compose.staging.yml` (api +
  worker + beat + one-shot `migrate` + portal + Postgres/Redis/RabbitMQ/ES),
  `Caddyfile` as the only host-exposed service (auto-TLS for `staging.<domain>`
  + `api-staging.<domain>`), `scripts/gen_staging_env.sh` (secrets →
  `.env.staging`, git-ignored; template in `.env.staging.example`),
  `scripts/seed_platform_admin.py` (idempotent first-login superuser),
  `scripts/deploy.sh` + `make staging-*` / `make deploy`. Runbook:
  `docs/deployment/hetzner-staging-runbook.md`. Spec/plan:
  `docs/superpowers/{specs/2026-07-16,plans/2026-07-17}-staging-deployment*.md`.
  NOT production: no backups (Phase 4), observability (Phase 5), or rate
  limiting (Phase 6) yet — staging data is volume-only.
- **Database roles** (launch-readiness C2, 2026-12-28). api/worker/beat connect
  as `sacco_app` (no superuser, owns nothing, DML only); `sacco_owner` owns
  every schema object and is used only by `migrate` and the `provisioner`
  Celery worker, which alone consumes the `provisioning` queue
  (`provision_tenant` is routed there in `app/workers/celery_app.py`). The
  `sacco` superuser is for `scripts/setup_db_roles.py` (one-shot `db-roles`,
  run by `deploy.sh` before migrating; `make db-roles`, which `make migrate`
  calls, on dev) and infra only. App code runs NO DDL: new runtime DDL needs
  the owner role, so put it in a migration or an owner-run `SECURITY DEFINER`
  function (precedent: `platform.next_invoice_seq_value`, platform migration
  017). Never make `sacco_app` a member of `sacco_owner` or grant it CREATE.
  Design: `docs/superpowers/specs/2026-12-28-db-role-split-design.md`.

### Phase 2 — Admin Portal key decisions
- **Stack**: Next.js 15 App Router + React 19, TypeScript strict (`noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`), Tailwind v4 + shadcn/ui, Playwright e2e.
- **Location**: new top-level `admin/` workspace (separate deployable, no Python code).
- **Auth**: consumes existing `/platform/auth/token` + `/auth/token` JWT endpoints. Refresh token in httpOnly cookie; access token in memory.
- **No new API endpoints** unless discovered necessary during build. One optional exception: `GET /platform/admin/dashboard-stats` aggregate endpoint.
- **Screen inventory** (28 screens across 7 nav groups): Tenants, Users, Billing, Approvals, Audit, Operations, Settings — full inventory in the roadmap doc.
- **Roles**: Platform Superuser / Admin / Finance / Support (4 tiers, enforced at API layer via `app/platform_/auth.py`'s `get_current_platform_user_with_role(role)` factory and the `CurrentAdmin` / `CurrentFinance` / `CurrentSupport` shortcuts).

### Phase 3 — Notifications key decisions
- Code lives in `app/core/notifications/` (cross-cutting).
- Ships with `NullNotificationProvider` and `LogNotificationProvider` only. No real email/SMS in v1.
- Outbox-pattern integration: `NotificationService.publish()` writes to outbox; Celery consumer dispatches.
- 9 initial event codes: `password_reset`, `maker_checker_pending/approved/rejected`, `invoice_issued/overdue`, `subscription_suspended`, `system_announcement`, `member_activated`.

### Admin portal contracts (do not violate)

A. The portal is a CLIENT of the existing FastAPI. No business logic.
B. **Zero new API endpoints in Phase 2.** All backend additions ship in Phase 1.7. If a sub-plan thinks it needs a new endpoint, stop and surface.
C. Access token in memory. Refresh token in httpOnly Secure SameSite=Strict cookie. Never `localStorage`, never `sessionStorage`, never plain cookies.
   Access tokens last 15 minutes; on a 401 the api-client renews through the
   portal's own `/api/auth/*-refresh` route and resends the request once with
   the same body and `Idempotency-Key`. Only a 401 from that route ends the
   session (→ sign-in page); an outage answers 502. The API does not rotate
   refresh tokens, so never write its null `refresh_token` to the cookie. The
   root layout's `AuthProvider` must not set an audience: it overwrites the page's.
D. UI permission gating is UX only. API enforces.
E. Strict CSP. No `dangerouslySetInnerHTML`. No user-controlled HTML rendering.
F. Password tokens are never shown to anyone but their owner (exception: a member's set-password code, shown once to staff). Never in URLs, query strings, or logs. **One exception:** the password EMAIL carries a single-use link (15 minutes when the person asked, 24 hours when an admin added or reset them) with the token in the URL **fragment** (`#token=`); `ResetPasswordForm` reads it and clears it from the address bar. See "Outgoing email contracts".
G. Subscription-gate responses: 402 → "Subscription past due — payment required" screen with link to billing; 403 (from gate) → "Account suspended — contact platform admin". Platform admin context is NOT gated.
H. Money via `<Money amount currency />`. Dates via `<FormattedDate>` / `<FormattedDateTime>` / `<AuditTimestamp>` / `<RelativeTime>`. Never raw `toLocaleString`.
I. All tables: TanStack Table via `@sacco/ui` DataTable. Server-side pagination, sort, filter. URL state via nuqs.
J. All forms: React Hook Form + Zod. Schemas in `@sacco/schemas`.
K. Maker-checker UI patterns: action buttons labeled "Request X" not "X" when they create approval requests; confirm dialog explicitly states "This creates an approval request, not executes"; pending-approval banner on records with open approvals; approval inbox shows quorum ("1 of 2").
L. `Idempotency-Key` auto-injected on all POST/PUT/PATCH/DELETE by the API client (UUID per user intent — same UUID across retries of the same form submission).
M. No client-side data fetching for initial render. Server components fetch via the typed client; client components mutate via TanStack Query.
   A page must show what the server holds now. Two pieces guarantee it, so
   keep them: `RouterRedraw` in the root layout (works around a Next 15 bug that
   leaves `router.refresh()` undrawn in production builds, vercel/next.js#86055,
   and reloads on Back/Forward), and `staleTimes` 0 in `next.config.mjs`. The bug
   does not show in `next dev`: check refresh behaviour on a real build. The redraw
   part can go once the portal is on Next 16.3+.
N. Do NOT modify anything outside `admin/` except: `docker-compose.yml` (add admin service), `Makefile` (add `admin-*` targets), `CLAUDE.md` (append portal subsection, update Phase 2 stack to "Next.js 15"), `.gitignore` (admin entries). Backend code, alembic, docker/, scripts/, tests/, app/ stay untouched.
   - **Scope exception (Phase 4 — Backups & DR):** Phase 4 is a sanctioned exception to this rule. It edits `docker-compose.yml` (postgres archiving image + `backup` sidecar), adds `infra/backups/` (pgBackRest config, sidecar image + scripts, systemd units), `app/platform_/ops/` + platform migration 014, and the operator surface `admin/apps/portal/app/platform/(authed)/operations/backups/`. See "Ops module contracts" below.
   - **Scope exception (Phase 5 — Observability & Monitoring):** Phase 5 is a
     sanctioned exception to this rule. It touches `app/core/observability/`,
     `app/main.py`, `app/workers/celery_app.py`, a handful of instrumentation
     call sites (iam auth services, the outbox worker, the maker-checker
     service, the reporting beat), `docker-compose*.yml` (env vars only —
     `LOGFIRE_TOKEN` passthrough, no new services), `pyproject.toml` (the
     `logfire` dependency), `infra/observability/logfire/` (committed
     dashboard + alert definitions), and `docs/` (the observability runbook,
     metrics catalogue, alert runbooks). It does NOT touch `admin/` or
     `alembic/`. See "Observability contracts" below.
   - **Scope exception (Phase 6 — Rate Limiting & Abuse Protection):** Phase 6
     is a sanctioned exception to this rule. It adds `app/core/rate_limit/`
     and `app/platform_/rate_limits/`, and touches `app/main.py` (middleware +
     router wiring), `app/core/config.py` (the two `RATE_LIMIT_*` settings),
     `app/core/observability/metrics.py` (the two `sacco_rate_limit_*`
     handles), the admin portal
     `admin/apps/portal/app/platform/(authed)/settings/rate-limits/` (+ the
     `@sacco/schemas` rate-limit types and the `@sacco/api-client` rateLimits
     resource/query-keys), `infra/observability/logfire/alerts/` (the
     block-rate alert), and `docs/` (rate-limit policies, metrics catalogue,
     alert runbook). It does NOT touch `alembic/` — there is no migration
     (per-plan overrides reuse `subscription_plans.features`). See "Rate
     limiting contracts" below.
   - **Scope exception (Phase 7 — Tenant Offboarding & Retention):** Phase 7
     is a sanctioned exception. It adds `app/platform_/tenants/`
     (`offboarding_service.py`, `events.py`, `beat.py`) + touches
     `app/platform_/models.py` (Tenant lifecycle columns +
     `TenantLifecycleEvent`) and that module's `api.py`/`schemas.py`/
     `executors.py`/`service.py`, `app/core/db.py` (the read_only gate),
     `app/core/config.py` (three `OFFBOARDING_*` settings),
     `app/core/notifications/` (`offboarding_consumer.py` + 4 catalog/seed
     rows), `app/workers/celery_app.py` (the consumer + 3 transition beats),
     `alembic/platform/015`, `infra/offboarding/` (archival scripts + systemd),
     the admin portal (`tenants/[id]` offboarding section + `tenants/archived`
     list + `@sacco/schemas`/`@sacco/api-client`/`StatusBadge` tenant-lifecycle
     types + the `platform.tenants.offboard` permission),
     `infra/observability/logfire/alerts/` (the archive-stuck alert), and
     `docs/`. See "Tenant offboarding contracts" below.
   - **Scope exception (Phase 9 — Security Hardening, internal slice):**
     Phase 9 is a sanctioned exception. It adds `app/core/security/headers.py`
     and `app/platform_/security/` (models/schemas/service/api/beat), touches
     `app/main.py` (middleware + router + prod docs lockdown),
     `app/workers/celery_app.py` (the `scan-dependencies` beat),
     `pyproject.toml` (`pip-audit`), `alembic/platform/016`,
     `.github/workflows/security-scan.yml`, `tests/security/`, the admin portal
     (`/platform/settings/security` dependency section,
     `/platform/security/incidents`, `@sacco/schemas`/`@sacco/api-client`
     security types/resource, the `security_incident` status map,
     `useTableUrlState`'s `paramPrefix`, three `platform.security.*`
     permissions), and `docs/security/`. See "Security module contracts"
     below.
O. The notification bell is LIVE (Phase 3 increment 3): `NotificationBell`
   (@sacco/ui, presentational) fed by `AppShellNotificationBell`, which polls
   the audience's `/…/notifications/me` feed every 60s via TanStack Query (the
   one sanctioned shell client-fetch — the bell lives in the shell, not a
   page). Clicking an unread item marks it read via `POST .../{id}/read`.
   Preferences pages per audience: `/platform/settings/notifications`,
   `/notifications/preferences`, `/member/notifications/preferences` (reached
   from the bell footer — no dedicated nav items for the tenant/member pages).
   `NotificationBellStub` remains exported for Storybook only.
P. Design tokens are owned by `docs/tokens.css` (the canonical source).
   `admin/packages/ui/src/tokens.css` is a byte-identical copy consumed by the
   portal app and Storybook. Editing tokens means editing the canonical file
   and running `cp docs/tokens.css admin/packages/ui/src/tokens.css`. The
   `scripts/check-tokens-sync.sh` script enforces this in CI; PRs that drift
   are rejected.

Q. shadcn/ui components are **forked once** into
   `admin/packages/ui/src/components/`. They are not pulled from the shadcn
   registry at runtime. Forks consume semantic tokens via
   `var(--color-...)` references; literal hex values in component code
   are a contract violation. To add a new shadcn component, fork it from
   the latest registry, replace literal colours with token references,
   and submit as a PR.

Q2. **Theme preferences** (light/dark/system mode, accent, font size) are a
   per-device user setting stored in the `sacco_theme` cookie
   (`{mode,accent,fontSize}`, `SameSite=Lax`, not httpOnly). The root layout
   reads it server-side and stamps `data-theme`/`data-accent`/`data-font-size`
   on `<html>`; a static pre-paint inline script (`THEME_SCRIPT`) resolves
   `system` mode before first paint. That inline `<script>` is the ONE
   sanctioned `dangerouslySetInnerHTML` (contract E) — a constant with no
   user data. Dark mode, the four accent presets (blue/green/amber/slate; the
   default violet ramp needs no block), and font scaling (`--font-scale`,
   type-only) live ENTIRELY in the token semantic layer (`docs/tokens.css`,
   copied per contract P). Components never hardcode theme colors (contract Q);
   the sole exception is the accent-swatch fill map inside
   `@sacco/ui`'s `ThemeControls` (comment-marked). Cookie server/client split:
   `next/headers` lives only in `theme-cookie.server.ts` (never imported by a
   `"use client"` module). SACCO logo + profile-picture uploads are a separate
   future spec (need file storage).

R. Numbers and money are rendered through the typed primitives from
   `@sacco/ui` only: `<Money>`, `<Percentage>`, `<Count>`. Each enforces
   tabular numerals and the currency registry's precision rules. Inline
   `toLocaleString` calls are a contract violation and should be flagged
   in review. The seven supported currencies (UGX/KES/TZS/RWF/USD/EUR/GBP)
   live in `admin/packages/ui/src/utils/currency.ts`; adding a new one
   is a single-row PR. Money without a currency is meaningless — callers
   either wrap in `<TenantCurrencyProvider>` or pass `currency` explicitly.

S. Domain statuses (loan, member, tenant, savings account, fee assessment,
   approval request, subscription, invoice, payment) render through
   `<StatusBadge entity status />`. The mapping tables live in
   `admin/packages/ui/src/components/StatusBadge/status-maps.ts`. Adding a
   new status means adding a row in that file; never hand-pick a `Badge`
   variant for a domain status. Unknown statuses render in `neutral` with
   the raw value so the operator can see what came through.

T. Every list screen in the portal renders through `<DataTable>` from
   `@sacco/ui`. Server-side pagination, sort, and filter; URL-synced
   state via `useTableUrlState` (page, pageSize, sort, dir, density,
   plus `f_<key>` per filter). When several tables share one page, give
   each a distinct `paramPrefix` (e.g. `findings_` → `findings_page`,
   `findings_f_<key>`); unprefixed keys are the default. Hand-rolling a `<table>` for a list of
   records is a contract violation. The five visual states
   (data / loading / empty / filter-empty / error / permission-denied)
   are handled by the component; consumers configure them via props.
   Column visibility and density persist per-user via the
   `sacco_table_prefs` cookie. Client-side CSV export covers the loaded
   page only; large-dataset CSV is a reporting endpoint (sub-plan 29),
   not a table export. Every `TData` must extend `{ id: string }` so
   `getRowId` keeps selection stable across pagination.

U. Form fields render through `<FormField control name label render />`
   from `@sacco/ui`. The render prop returns the inner field
   (`<Input>` / `<MoneyInput>` / `<PercentageInput>` / `<DateInput>` /
   `<DateRangeInput>` / `<ReadOnlyField>` / shadcn `<Select>` / etc.).
   FormField owns label / required-indicator / help / error /
   `aria-describedby` wiring; the field stays presentational. Hand-rolling
   the label-input-error triad is a contract violation. Money inputs use
   `<MoneyInput>` only (it reads precision from the currency registry);
   `<input type="number">` for currency amounts is forbidden.

V. Every action button that creates an approval request renders through
   `<MakerCheckerConfirmDialog>` from `@sacco/ui`. The dialog's copy
   ("This will create an approval request, not execute…" + the confirm
   button labelled "Create Approval Request") is intentionally locked.
   Records with open approvals render `<MakerCheckerBanner>` above the
   record body. Destructive confirmations use the base `<ConfirmDialog>`
   with `destructive`. Custom inline confirms or browser `confirm()`
   calls are contract violations.

W. Entity detail pages render `<AuditBar entityType entityId />` from
   `@sacco/ui`. Until the Phase 1.7-F audit-log query endpoint ships,
   the component renders a placeholder; the prop shape is the future
   API contract. Hand-rolling an activity panel is a contract violation
   even while the backend is pending — the placeholder is the single
   source of truth so the day the endpoint lands it lights up everywhere.

X. Long forms (loan applications, member onboarding) wire
   `useDraftAutoSave` from `@sacco/ui` against a stable per-user form
   key. On mount, the consumer calls `restore()` and prompts the user
   to resume if a draft exists; on successful submit, the consumer
   calls `clear()`. Drafts persist to `localStorage` keys prefixed
   `sacco_draft:`. Persistence is debounced 750ms — do not call
   `clear()` between keystrokes.

## Conventions
- All async functions and database calls. No sync DB code.
- Pydantic schemas in schemas.py, SQLAlchemy models in models.py, business logic in service.py, FastAPI router in api.py.
- Test every service method. Integration tests use a real Postgres in Docker.
- Migrations: alembic/platform/ for shared schema, alembic/tenant/ for per-tenant schema.
- All tenant model tables declare NO schema; resolved at runtime via search_path.
- Platform tables: __table_args__ = {"schema": "platform"}.
- Idempotency keys on any operation that could be retried.
- A reused idempotency key must repeat the original request. Money services compare
  the recorded details with `ensure_same_request` (`app/core/idempotency.py`) and
  raise `IdempotencyConflict` (409, `code: "idempotency_conflict"`) when they differ;
  never return the old result for a different amount or account.
- Portal forms that post money get their key from `useIdempotencyKey`
  (`admin/apps/portal/src/lib/idempotency.ts`): keep it while the outcome is
  unknown, renew it after a success or a conflict, and report failures with
  `toastPostError`. A key held in `useState` for the life of the page makes the
  second transaction look posted when it was not.

## What NOT to do
- Do not introduce ORMs other than SQLAlchemy.
- Do not store balances as the source of truth — derive from journal lines.
- Do not delete or update rows in financial tables (the DB rejects it — see rule 4).
- Do not bypass maker-checker by adding "admin override" shortcuts.
- Do not hardcode tenant logic; everything is multi-tenant from day one.
- Do not add new top-level dependencies without justification in commit message.

## Files Claude should always read for context
- CLAUDE.md (this file)
- app/core/ (any time touching cross-cutting concerns)
- The module's own models.py + service.py before editing that module

## Core module contracts (do not violate)
- **Save first, then reply.** Routes and dependencies take their session as `TenantDB`,
  `PlatformDB` or `TenantSchemaDB` from `app/core/db.py`, never as `Depends(get_..._session)`.
  Those carry `scope="function"`, which makes FastAPI commit before it sends the reply; the
  default scope replies first, so a failed save looks like a success. Any other `yield`
  dependency needs the same scope (`tests/core/test_reply_after_save.py` checks every route).
  The session is closed once the handler returns: don't use it from a streaming response or a
  background task. These sessions keep their `search_path` after a commit mid-request.
- A database error on a write answers 500 `code: "save_unconfirmed"`, never "not saved": a save
  whose connection dropped may have gone through. Retrying with the same idempotency key is safe.
- Direct RabbitMQ client usage is forbidden outside `app/core/outbox/`. All events go through `EventPublisher.publish()`.
- All event consumers must check `processed_events` before acting. At-least-once delivery is the contract.
- Approvable operations must be registered via `@approval_executor` and invoked through `ApprovalService`. Direct execution paths for approvable operations are forbidden.

## Platform_ module contracts (do not violate)
- Tenant provisioning is asynchronous. POST /platform/tenants returns 202 with a status_url. Clients poll GET /platform/tenants/{id}. Direct schema creation outside the provisioning workflow is forbidden.
- Platform auth uses RS256 JWT tokens when PLATFORM_AUTH_MODE=jwt (default). The stub (X-Platform-Actor-ID header, no crypto) requires PLATFORM_AUTH_MODE=stub and is forbidden in production. Do not add password or login logic to platform_/ — that belongs in IAM.
- Do not add password handling, login routes, or /me endpoints to platform_. Those belong in IAM.
- Platform users acting inside a tenant context send both X-Platform-Actor-ID and X-Tenant-Slug. Audit records actor_type='platform_user' and actor_id=<platform_user.id> in the tenant audit_log.
- run_tenant_migrations() in app/platform_/provisioning/migrations.py is the canonical way to run tenant Alembic migrations. Do not use subprocess or direct psycopg2 calls for this.
- Tenant lifecycle endpoints (`PATCH /platform/tenants/{id}`,
  `POST .../suspend`, `POST .../reactivate`, `POST .../assign-plan`) are the
  ONLY HTTP paths to mutate `tenants.name`, `tenants.is_active`,
  `tenants.status`, `tenants.subscription_status`, or
  `tenants.current_subscription_id`. Direct UPDATE from anywhere outside
  `TenantService` (for name/status/is_active/subscription_status) or
  `SubscriptionService` (for current_subscription_id, set automatically by
  `assign`) is forbidden. The `tenant.suspend` maker-checker executor is the
  only path that calls `TenantService.suspend()`. `reactivate` is direct —
  no maker-checker — because re-enabling a tenant is a less destructive
  operation and the operator's intent is the authorising signal. Slug and
  schema_name remain immutable.
- `GET /platform/admin/dashboard-stats` (admin gate) returns a single aggregate
  view used by the portal dashboard. Cached in Redis for 60 seconds under key
  `dashboard:platform:stats`. The response shape (`DashboardStatsOut`) is the
  contract — adding new metrics is fine, renaming or removing existing keys
  requires a portal-side coordination. When Redis is unavailable, the
  endpoint falls through to a fresh computation; this is documented degraded
  behaviour, not a fault.
- The dashboard-stats Redis fallback path is **deliberately silent** — no
  logging on cache-decode failure, no logging on cache-write failure. Adding
  logs here would either spam during Redis flapping or stay quiet when needed.
  The portal's "Last updated" timestamp is the operator's signal of freshness.
- The dashboard-stats endpoint must NOT accept a `force_refresh` (or
  equivalent cache-bypass) query parameter. If the portal needs fresher data,
  shorten the TTL — do not give clients a knob that lets every dashboard
  reload skip the cache. Likewise, do not invalidate the cache on billing /
  tenant writes; the 60s TTL is the contract.
- The dashboard-stats MRR aggregation counts only subscriptions with status
  `active` or `trialing`. `past_due`, `suspended`, and `cancelled` do not
  count. If finance needs a different convention, expose a second metric
  rather than redefining this one.

## IAM module contracts (do not violate)

- `PLATFORM_AUTH_MODE=jwt` and `TENANT_AUTH_MODE=jwt` are the production defaults. `stub` mode requires explicit opt-in and is forbidden when `APP_ENV=production`.
- `JWT_KEK` must be a base64-encoded 32-byte key-encryption-key. It is required at `Settings()` construction time whenever either auth mode is `jwt`. Never hardcode a KEK.
- `verify_boot_keys()` is called at startup when either auth mode is `jwt`. Do not remove or bypass this call.
- RSA signing keys are rotated by the Celery beat job (`rotate_signing_keys_if_due`). Do not create or delete signing key rows directly — use `KeyService`.
- Session revocation is immediate: `SessionService.is_jti_valid` checks Redis on every token decode. Do not skip this check in auth dependencies.
- **Refused sign-ins and password codes are recorded** (`login_failed`, `login_locked`,
  `password_reset_failed`) through `save_refusal` (`app/modules/iam/refusals.py`), which rolls
  back, saves the entry on its own and never changes the reply. An audit row merely added before
  raising is lost with the rollback. Entries hold a reason and the visitor's IP
  (`visitor_ip`), never the password or code; an unknown email is masked (`mask_email`).
  Unknown and closed accounts must get the same lockout, password work (`check_password`) and
  answer as real ones. The rate limits on sign-in and reset-confirm are what bound the log:
  loosening them lets one address write more. Portal routes that sign in pass on
  `visitorAddress(request)`.
- Lockout is enforced only at the login endpoints (`login` of the platform, tenant and member auth services), for every email, known or not. Do not add lockout checks to the JWT dependency or to token refresh/logout.
- `reset_request()` must always return `None` regardless of whether the email exists. Never reveal user existence via this endpoint (anti-enumeration).
- Password reset tokens are single-use (15-minute TTL). `reset_confirm()` checks and atomically consumes them through `app/modules/iam/reset_links.py` (`require_unused` / `consume`); do not bypass it. Emailed-link tokens are kept only as a SHA-256 hash, one per person (a newer link invalidates earlier ones), and are refused outright when Redis is unavailable. Operator-issued tokens keep the per-JTI Redis key. `reset_request()` never creates or logs a token, and is capped at 5 requests per account per hour.
- All auth operations write to `audit_log` via `write_platform_auth_event` / `write_tenant_auth_event`. Do not remove these calls. For failed login attempts, actor_id may be `None` (unknown user) — the nil UUID is used as record_id in that case.
- JWT token audiences: platform tokens use `aud="platform"`, tenant tokens use `aud="tenant:<slug>"`. A token issued for one tenant is rejected by another tenant's endpoints.
- `CurrentPlatformUser` is exported from `app.platform_.auth`. `CurrentTenantUser` is exported from `app.modules.iam.dependencies`. Do not import the underlying dependency functions directly into route handlers.
- **Who runs a SACCO.** The platform creates a SACCO with its admin
  (`admin_email` is required), restores its admins, bills, suspends and
  verifies. Everything inside a SACCO (members, staff, products, money)
  belongs to its own people. Do not add platform routes that do SACCO work.
- **Staff roles:** each SACCO defines its own; a person may hold several and
  their permissions add up. The catalogue is fixed in code
  (`app/modules/iam/permissions.py`); roles are data (tenant migration 027) and
  `RoleService` is their only writer. Design:
  `docs/superpowers/specs/2026-12-31-staff-roles-design.md`.
  - Every staff route, reads included, declares `needs("area.action")` (several =
    any of them). `tests/security/test_sacco_roles.py` fails on a route missing
    from its map. Never branch on `is_admin` or a role's name to decide access.
  - `is_admin` IS the Admin role: the fixed `ADMIN_PERMISSIONS`. It views,
    manages and approves but does no daily entry. Admin-only permissions can't go
    into a role.
  - Permissions are read from the database on every request; don't cache them or
    put them in tokens.
  - Nobody changes their own roles or gives out a permission they don't hold
    (admins may give any grantable one); a role somebody holds can't be deleted.
  - Portal: pages call `getTenantPageContext(...anyOf)`, components use
    `StaffGuard` / `staffCan`, and `nav-config.tsx` gates the menu. A new
    permission = a catalogue row + the same key in `@sacco/schemas`
    `STAFF_PERMISSIONS`; two tests keep pages and keys in step.
- **Staff approvals:** each SACCO operation names its request and approve
  permission where its executor is registered, and `ApprovalService` checks the
  approve permission on every approve and reject. The number of approvers is fixed
  when the request is made, from `approval_terms` (never the caller alone): the
  highest of the caller's, the product's rule, and two above the SACCO's
  `approval_settings.two_approver_amount` (off until set). A new operation that
  moves money must register its amount there.
- `StaffService` (`app/modules/iam/tenant_users/staff_service.py`) is the only
  staff CRUD. `/staff` (SACCO admin) sees all staff;
  `/platform/tenants/{tenant_id}/users` (`CurrentAdmin`, not subscription-gated)
  runs it with `admins_only=True`: only admins, never a role change, ordinary
  staff → 404, and the SACCO's other admins get a `platform_admin_change`
  notice. The last active admin can't be demoted or deactivated (409).
- Shadow users (`impersonation_id IS NOT NULL`) never appear in either list and
  can't be edited or reset (404).
- Adding or resetting staff (by the SACCO admin, the platform, or provisioning)
  emails the person a 24h single-use link (`staff_set_password`). The caller
  never receives a link or code: do not return one from any staff route.
  `password_email_on: false` in the response means this system sends no such
  email, and the portal says so.
- Platform user roles follow a strict hierarchy: `superuser > admin > finance > support`.
  Enforced by `get_current_platform_user_with_role(role)` in `app/platform_/auth.py`.
  `with_role("admin")` accepts admin and superuser; `with_role("finance")`
  accepts finance, admin, and superuser; `with_role("support")` accepts
  anyone authenticated; `with_role("superuser")` accepts superuser only.
- `is_superuser` is the deprecated mirror of `role='superuser'`. The
  `PlatformUserService` keeps the two in sync on create and update. Existing
  code that depends on `is_superuser` continues to work. New code should
  depend on `role` and the role-based dep shortcuts.
- Default gate policy on `/platform/*` routes: **support+ for read,
  admin+ for write**, with explicit exceptions:
  - `POST /platform/users` (create), JWT key admin routes, and
    `POST /platform/tenants` (create) require `CurrentSuperuser`.
  - Billing read endpoints require `CurrentFinance` (billing data is
    sensitive even read-only).
  - `POST /platform/billing/invoices/{id}/payments` (record) requires
    `CurrentFinance` — recording is the finance staff's job; approval
    requires `CurrentAdmin`.
  - Support access request / active / detail / end / mint-token endpoints
    accept any authenticated platform user (the SACCO admin's approval and
    the impersonator-only checks provide the gate).
- New `/platform/*` routes should declare the required role explicitly at
  the dep level. Choose the lowest tier that is operationally correct —
  raising the bar later requires coordinating with portal permission UX.

## Member auth contracts (Phase 4a — do not violate)

- Member portal credentials live as columns on the tenant-schema `members`
  table (`hashed_password`, `portal_enabled`, `last_login_at`). There is no
  separate `member_users` table. Sessions live in `member_sessions`.
- All member login/password logic lives in `app/modules/iam/member_auth/`
  (IAM owns credentials). The operator "enable portal access" action lives in
  the members module but delegates to `MemberAuthService.enable_access()` — the
  members service never writes credentials directly.
- Member access/refresh tokens use `aud="member:<slug>"` — a distinct namespace
  from operators (`tenant:<slug>`) and platform (`platform`). The signing key is
  reused: `KeyService.get_active_signing_key("tenant")`. The `aud` claim is the
  isolation boundary; do not add a new signing-key audience for members.
- Login eligibility = `portal_enabled AND hashed_password IS NOT NULL AND
  status='active'`. Login returns a generic 401 for unknown/ineligible members
  (anti-enumeration); `POST /member/auth/password-reset/request` always 204s.
- **Member portal access is the one place staff see a code.** Staff get a 24h
  code to hand over AND the member is emailed their own link
  (`member_set_password`). Using either ends the other, and a newer code ends
  the older one (`reset_links.remember_code` / `consume`); keep it that way, or
  staff could change a password the member already chose.
- Operator-issued set-password tokens have a 24h TTL
  (`OPERATOR_SET_PASSWORD_TTL`); self-service reset tokens 15min. Both reuse
  `reset_tokens.py` + the `POST /member/auth/password-reset/confirm` flow.
- `last_login_at` is written via a targeted UPDATE that bypasses the
  `AuditableMixin` diff (no audit row per login). Member auth events use
  `write_member_auth_event` with `actor_type="member"`.
- `CurrentMember` (from `app.modules.iam.dependencies`) is the only member auth
  dependency; route handlers import it, never the underlying function.
  `MEMBER_AUTH_MODE` (default `jwt`) selects jwt vs stub; `stub` is forbidden
  when `APP_ENV=production` (boot guard in `app/main.py`).
- Member-scoped read endpoints live per-module under `/member/*`
  (`/member/me`, `/member/savings`, `/member/shares`, `/member/loans`,
  `/member/fees`), each gated by `CurrentMember` + the subscription gate
  (`get_tenant_session`). They reuse existing query services filtered to
  `current_member.id` and never accept a client-supplied member_id.
  Cross-member access returns **404**, never 403. Members may write **only**: a
  KYC submission (`POST /member/me/kyc`) and a loan application
  (`POST /member/loan-applications`) — no other member mutations, no
  member-side maker-checker.
- The `/member/savings` list returns `MemberSavingsAccountOut` (adds derived
  `balance` + lien-aware `available_balance`). This is the one 4a read-API
  extension made during the 4b portal build; both figures derive from
  `SavingsService.get_balance` / `get_available_balance` (never stored).
- Member loan apply (`POST /member/loan-applications`) is a handler-level wrapper
  over `LoanApplicationService.submit`: `member_id` = `submitted_by` = the current
  member, `disbursement_destination` derived from the product (`member_savings`
  if allowed, else the first allowed destination), `disbursement_account_id` left
  NULL for the operator, idempotency key from the required `Idempotency-Key`
  header. No handler-level status guard — the member auth dep already rejects
  non-active members (403, the 4a eligibility rule); product bound violations
  → 422. The application flows into the UNCHANGED `credit.approve_application`
  maker-checker (`requested_by` = the member's id — a plain UUID column, no FK).
  `GET /member/loan-products` is the member-facing product read: active products
  only, slim shape (no GL codes / approval / write-off config).
- `GET /member/statement?from_date=&to_date=&format=pdf|html` (reporting module,
  `member_router`) renders the consolidated statement (savings + shares + loans +
  fees) on demand via `MemberStatementService` + WeasyPrint — live data, NOT
  materialized report runs. Always scoped to the current member (no id params).
  Empty data → valid empty-state PDF, 200; `from_date > to_date` → 422. The range
  filters transaction rows and fee assessments; loans always show the current
  snapshot + active schedule. The portal downloads through the
  `/api/member/statement` Next.js proxy (member Bearer token is server-side).
  Member nav: Dashboard / Savings / Shares / Loans / Fees / Statements / Profile.

## Member details contracts (do not violate)

- Staff change a member's details only through `MemberDetailsService`
  (`app/modules/members/details.py`). `PATCH /members/{id}` (`members.edit`) saves
  contact details at once; name, birth date, ID fields and **email** go through the
  `members.change_identity` operation (`POST /members/{id}/identity-changes`,
  `members.identity_request` → `members.identity_approve`). The two field lists are
  the `ContactValues` / `IdentityValues` schemas; a field is in exactly one.
- Every change sends the value the person saw (`seen`). If the record differs, it is
  refused (409; an approval stays pending), never overwritten.
- Members who left (`exited`) can't be edited, and leaving withdraws an open request.
- Any change of `members.email`, KYC approval included, calls `sign_in_email_changed`
  (`app/modules/iam/member_auth/email_change.py`) in the same transaction: it ends
  sessions, unused links and codes, and sends `member_email_changed` to the OLD
  address, without the new one. An email a member signs in with is never blanked.
- A waiting KYC submission follows staff corrections in the fields the member left
  alone; otherwise approving it would bring old values back.
- Refusals and logs name fields and member numbers, never the values.

## Member portal (Phase 4b)

- The member self-service portal is a **fourth audience** inside the existing
  `admin/apps/portal` Next.js app, under a real `/member/*` path segment with a
  `(authed)` route group, mirroring the operator (`tenant`) layout. It is a pure
  client of the `/member/*` API — read-only except the two permitted member
  writes (KYC submission + loan apply); the consolidated statement PDF ships via
  `/member/statement`; the notification bell is live per contract O (Phase 3
  increment 3) — member preferences at `/member/notifications/preferences`,
  reached from the bell footer, not the member nav.
- Auth plumbing clones the operator `tenant` variant with a new `member` variant:
  `MEMBER_REFRESH_COOKIE = "sacco_refresh_member"` (httpOnly, 8h), the
  `/api/auth/member-*` route handlers, `getServerAccessToken("member")` /
  `getServerCurrentUser("member")` (hit `/member/auth/refresh` + `/member/auth/me`
  with `X-Tenant-Slug`), `getMemberPageContext()`, and the `member`
  `initialAuthContext` in `AuthProvider` / token-store (refresh →
  `/api/auth/member-refresh`).
- `AppShellHeader` / `AppShellSidebar` / `LoginForm` / `ForgotPasswordForm` /
  `ResetPasswordForm` each gained a `member` variant. The member nav is
  Dashboard / Savings / Shares / Loans / Fees / Profile. Middleware gates
  `/member/*` (public: login/set-password/forgot-password/reset-password)
  on `sacco_refresh_member`, checked before the tenant branch.
- Set-password reuses the reset form (identical confirm endpoint); the token is
  read from `?token=`, or from `#token=` for emailed reset links (contract F).

## KYC tracking contracts (do not violate)

- **Core KYC tracker:** `app/core/kyc/` is pure (no DB, no I/O) and imports nothing
  from `app/modules` or `app/platform_`. `compute_completion` is the only completion
  computation; do not hand-roll completeness checks anywhere (backend or portal —
  the portal renders server-computed `KycCompletionOut`, never re-derives it).
- **SACCO org KYC:** values live in the tenant-schema `organization_profile`
  singleton, self-attested by the tenant admin via `/organization/kyc`. The
  required set is platform-global (`platform.sacco_kyc_requirements`). The
  `verified` flag is set ONLY by the platform verify/unverify endpoints (via
  `get_session_for_tenant_schema`) and only when completion `is_complete`
  (409 otherwise); any material value change resets it to false.
- **Portal surfaces:** operator `/organization/kyc` page (self-attest + completion),
  platform tenant-detail KYC section (verify/unverify via plain `ConfirmDialog` —
  direct operation, no maker-checker), platform `/platform/settings/kyc`
  requirements toggles. The shared checklist renders through
  `admin/apps/portal/src/components/kyc/KycCompletionCard.tsx`.
- **Member KYC:** the required set is per-tenant (`member_kyc_requirements`,
  operator-owned via `GET/PUT /members/kyc-requirements` — registered BEFORE the
  `/{member_id}` route). Completion is computed by `member_kyc_completion` in
  `app/modules/members/kyc.py` against `MEMBER_KYC_CATALOG` and surfaced on
  `GET /members/{id}/kyc` and `GET /member/me/kyc`. Shared requirement/completion
  Pydantic schemas live in `app/core/kyc/schemas.py`; org/platform modules
  re-export them.
- **Member KYC submissions:** `kyc_submissions` (tenant schema) holds proposed-field
  snapshots of the 11 non-locked catalog keys. `MemberSelfService.submit_kyc` is the
  only submit path: at most one `pending` row per member (partial unique index);
  resubmission supersedes the open pending row IN PLACE; reviewed rows are terminal
  history and never deleted. `KycReviewService.approve` is the only path that applies a
  submission to the member row (full snapshot replace, audited via AuditableMixin);
  it never touches member status — activation stays maker-checker. Review is
  single-reviewer, NOT maker-checker. Uniqueness (`national_id_number`, `email`) is
  enforced at approve time (409), never at submit. Operator surface:
  `GET /members/kyc-submissions[?status=]`, `GET/POST .../{id}[/approve|/reject]`
  (reject requires a reason) — registered BEFORE the `/{member_id}` route.
- **Gating:** KYC completion is informational only; it must not gate activation,
  transacting, or any request path in v1.

## Notifications contracts (Phase 3 increment 1 — do not violate)

- `NotificationService.publish()` (app/core/notifications/service.py) is the ONLY
  path that creates `notification_events` rows. It writes in the CALLER's
  transaction — the event row is the notification outbox; there is no RabbitMQ hop
  for direct publishes. Dispatch happens exclusively via the
  `dispatch_pending_notifications` beat (30s, `FOR UPDATE SKIP LOCKED`).
- Notifications never carry secrets (reset tokens, passwords) or sensitive PII.
  The template `variables` allow-list is enforced at publish time (unknown context
  key → ValueError). The password_reset token is never in the context; only the
  email itself carries it (see "Outgoing email contracts").
- Recipient kinds: `platform_user | tenant_user | member`. Templates live in the
  PLATFORM schema only; events/deliveries/preferences exist in both schemas.
- Providers are selected via `notify_email_provider` / `notify_sms_provider`
  settings (`null` default, `log` available). Adding a real provider must not
  change any call site or the dispatcher.
- `in_app` is provider-less: the event row is the feed item (`read_at` marks it
  read) and it writes NO delivery row. The dispatcher/beat is the only code that
  flips event `status` (the admin resend endpoint re-queues; it never marks sent);
  the self API touches only `read_at` and preferences.
- Preferences default to enabled (absence of a row = enabled) and are enforced at
  dispatch, never at publish. Exception: a catalog row's `required_channels`
  (password_reset email) can't be switched off; stored opt-outs are ignored. Retries cap at 3 attempts per channel; a channel
  with a `sent` delivery is never re-sent.
- Self API paths per audience: `/platform/notifications/me*`, `/notifications/me*`,
  `/member/notifications/me*`. Cross-recipient access → 404.
- Increment 2 (call sites) is wired: password_reset notices from the four reset
  flows (platform/tenant/member self-service + admin tenant-user reset — notice
  only, token never in context); maker-checker pending (all eligible checkers,
  maker excluded) and approved/rejected (maker; skipped silently when the maker
  is not a staff row — member-submitted operations get their module's own codes);
  KYC decisions (members module, with email); loan decisions (credit, in_app-only —
  credit may not read member rows). Billing codes are DERIVED: the billing services
  publish BillingInvoiceIssued/BillingInvoiceOverdue/BillingSubscriptionSuspended
  to the platform outbox and `notifications.billing_consumer` bridges them to
  tenant-admin feeds; `notifications.member_consumer` derives member_activated
  from the existing MemberActivated event. All consumer publishes carry dedupe
  keys; publish treats a code with NO active templates as allow-all context
  (strict allow-list resumes the moment templates exist).
- Increment 3 (portal surfaces) is wired: the portal catalog mirror lives in
  `admin/packages/schemas/src/notifications.ts` — adding an event code =
  backend catalog row + template seed + ONE portal catalog row (status-maps
  pattern). Preference pages render the catalog as a (code × channel) checkbox
  matrix and PUT the full rendered matrix (absence of a stored row = enabled).
  Admin template/event screens live at `/platform/notifications/templates` and
  `/platform/notifications/events` (settings.read to view; the API enforces
  admin for writes). Resend is a direct admin action via plain `ConfirmDialog`
  — no maker-checker. `NotificationsProviderBanner` on the platform
  templates/events/settings pages shows what the API is configured to deliver,
  from `GET /platform/notifications/delivery-status` (support+, no secrets).
  Template edit sends a diff-based PATCH (only changed fields). Phase 3 is
  complete.

## Outgoing email contracts (do not violate)

- `NOTIFY_EMAIL_PROVIDER=smtp` (`providers/smtp.py`, stdlib `smtplib`, verified
  TLS always) is the only provider that really delivers (`delivers = True`).
  Default stays `null`. Boot fails if any `SMTP_*`, `EMAIL_FROM`,
  `NOTIFY_EMAIL_START_AT` or (for resets) `PORTAL_BASE_URL` value is missing.
- For a delivering provider the dispatcher withholds email, keeping the in-app
  notice, when the code is not in `NOTIFY_EMAIL_EVENT_CODES` (default:
  the three password codes, `member_email_changed` and the three receipts) or the event predates `NOTIFY_EMAIL_START_AT`
  (so switching SMTP on can't flush a backlog). Withheld = no delivery row.
- The dispatch beat commits per event. Do not go back to one commit per batch:
  a sent email can't be rolled back, so a crash would send the batch again.
- **Password link — the ONLY secret allowed in a message**, carried by
  `password_reset` (15 min, the person asked), `staff_set_password` (24 h, an
  admin added or reset them) and `member_set_password` (24 h, staff set up a
  member's portal access). They share one Redis key per person, so the newest
  link is the only one that works. It is minted at send
  time by the builder `reset_links.py` registers with `send_time.py`, and must
  never reach the event context, delivery row, audit log or any log line.
  `reset_url` is deliberately missing from the template's `variables`, so
  `publish()` rejects it. The builder refuses impersonation shadows, inactive
  accounts, changed addresses and requests over 1 hour old. Links are built from
  `PORTAL_BASE_URL` (https except localhost), never from the Host header.
- **Receipts** (`loan_repayment_receipt`, `savings_deposit_receipt`,
  `savings_withdrawal_receipt`) are derived by `app/modules/members/receipts.py`
  from the committed outbox events `LoanRepaymentPosted`, `SavingsDepositPosted`
  and `SavingsWithdrawalPosted`; never publish them from the money path. Its
  `member_id` payload filter is what keeps pre-receipt repayments from getting
  receipts. No balances, member numbers or full loan references. Members with
  no email get the in-app receipt only.

## Search contracts (Increment 1 — do not violate)

- All search code lives in `app/core/search/` (cross-cutting; reads rows via
  raw SQL / the active-schema helper, imports no module models). Elasticsearch
  is the index; **Postgres is the source of truth**.
- The `reconcile_search_indexes` beat (~45s, watermark on `updated_at`) is the
  ONLY writer of ES documents. No query path writes to ES; no domain events are
  consumed (the existing events are milestone-only). Per-schema failures are
  isolated so one unprovisioned tenant can't abort indexing.
- One index per entity type (`sacco_tenants`, `sacco_members`); tenant-owned
  docs carry `tenant_schema`; doc id `<schema>:<uuid>` (tenant) or `<uuid>`
  (platform).
- **Operator search is schema-isolated server-side**: `GET /search` derives the
  caller's schema from the tenant session (never the client) and ANDs a
  mandatory `term` filter `tenant_schema=<schema>` into the ES query.
  Cross-tenant results are impossible. Results are limited to entities the
  person may view. `GET /platform/search` (support+) queries
  platform-entity indices only. These two are the ONLY query surfaces.
- The ⌘K command palette (`CommandPalette` in `@sacco/ui`, driven by
  `AppShellCommandPalette`) is live for platform + operator; member has none.
- The searchable entity set is the single source `app/core/search/registry.py`
  (`SEARCH_ENTITIES`): operator → members, loans, savings accounts, loan
  applications; platform → tenants, invoices, subscriptions, platform users.
  Adding an entity = one registry row + a document mapper + an index mapping
  (the reconcile + sweep are registry-driven). `resolve_indices(audience, types)`
  is the per-audience allow-list — the `types=` query param can only narrow
  WITHIN the caller's audience; a foreign type is dropped, never honored (the
  structural half of tenant isolation).
- Every hit carries `status`/`status_entity`; the palette renders a
  `<StatusBadge>` per result and a "Navigate" group derived from `nav-config`.
- A daily `sweep_deleted_search_docs` beat removes ES docs whose source row
  vanished (diffs ES ids vs source ids per index+scope), and all docs of a SACCO
  with no `platform.tenants` row left. It must read the index before that table,
  and delete nothing if the table is unreadable or empty. Terminal-state records
  (exited/void/cancelled/archived) stay searchable with their badge.
- **Cross-tenant member search is explicitly OUT** — platform never queries
  tenant indices; members are searchable only within their own tenant.
  Increment 2 complete. Scope exception: search touches `app/core/search/`,
  `app/workers/celery_app.py`, platform migration 013, and the palette portal
  code.

## Support access (impersonation) contracts (do not violate)

### Approval and limits

- **Only the SACCO's admin can grant access.** `ImpersonationService.request()`
  creates a `platform.support_access_requests` row (reason ≥ 10 chars, one open
  request per person and SACCO, lapses after 24h) and notifies the SACCO's
  admins. `SaccoSupportAccessService.approve()` is the only code that creates
  `platform.support_impersonations` rows. There is no platform-side approval,
  for any role; do not bring back the old maker-checker executor.
- **View-only.** `require_live_view_only_access` (`app/modules/iam/support_access.py`)
  runs in both tenant auth dependencies: any method but GET/HEAD/OPTIONS → 403,
  ended or expired access → 401 at once. Don't add exceptions.
- `IMPERSONATION_MAX_MINUTES` (default 30) caps access; token TTLs are cut to it.
- The SACCO decides and ends access at `/support-access` (`settings.support_access`,
  `sacco_api.py`); decisions are in its own audit log as table `support_access`.
- A row in `ended` or `revoked` state is terminal. Looking again needs a new request.

### HTTP + auth + audit (added in 02b)

- The `/platform/impersonations/*` router in
  `app/platform_/impersonations/api.py` is the only HTTP surface for the
  impersonation lifecycle. Direct service calls from outside this router or
  `sacco_api.py` are forbidden.
- `POST /platform/impersonations/{id}/mint-tenant-token` is the only path
  to obtain a tenant access token via impersonation. The endpoint is
  restricted to the original impersonator (platform_user_id match).
- Shadow `tenant_users` rows are auto-provisioned by
  `ImpersonationService.mint_tenant_token` on the first mint for an
  impersonation. They have `hashed_password=NULL`, `is_admin=true`,
  `is_active=true`, and `impersonation_id` set to the link. They cannot
  self-login (no password). They are reused for subsequent mints during
  the same impersonation.
- `tenant_users` listing endpoints (P1.7-04 / portal sub-plan 32) MUST
  filter `impersonation_id IS NULL` so shadows are invisible in operator UI.
- `tenant.audit_log` rows produced during an impersonated request carry
  `actor_type='tenant_user'`, `actor_id=<shadow_id>`,
  `actor_label='<platform_email> (impersonating)'`, and
  `impersonation_id=<support_impersonation.id>`.
  `platform.audit_log` is unchanged — it has no `impersonation_id` column.
- The tenant JWT and stub deps (`get_current_tenant_user_*`) both bind
  `impersonation_id` to structlog contextvars when the resolved tenant
  user has a non-null `impersonation_id` column. `AuditableMixin` reads
  the contextvar; do not bind `impersonation_id` from any other code path
  unless you are extending the audit trail intentionally.
- `DELETE /platform/impersonations/{id}` is restricted to the impersonator
  (`platform_user_id` match). `POST /platform/impersonations/{id}/revoke`
  is restricted to superuser (and admin once P1.7-05 ships). Both
  deactivate the shadow tenant_user and revoke all its tenant sessions
  in the same transaction.
- Token minting reuses the existing
  `KeyService.get_active_signing_key("tenant")` + `SessionService.create`
  + `tokens.service.encode_*_token` primitives. No bespoke crypto path.
- The minted token has `aud="tenant:<slug>"`, `sub=<shadow_tenant_user.id>`,
  `actor_type="tenant_user"`, and no `impersonation_id` claim. The audit
  trail is established at the dep layer (via contextvars) rather than at
  the token layer (via claims).
- HTTP responses for impersonation lifecycle endpoints:
  410 Gone — ended/revoked/expired; 409 Conflict — not yet active (no
  approval yet); 403 Forbidden — caller is not the impersonator;
  404 Not Found — id unknown.

See `docs/superpowers/decisions/2026-06-02-impersonation-design.md` for
the original design. Its platform-side approval was replaced on 2026-12-28.

## Audit log privacy (do not violate)

- Password hashes never enter an audit row (`_NEVER_LOGGED` in
  `app/core/audit/mixin.py`), and are stripped on read for older rows.
- The platform's view of a SACCO's log (`AuditEntryOut.for_platform`) hides
  before/after data and member names (`details_hidden`) for every table outside
  its short allow-list. A new table stays hidden until added there; never add
  one that holds member data. The SACCO sees its own log in full.

## Ledger account purposes + system numbers (do not violate)

- `chart_of_accounts.purpose` says what an account is for. Which form accepts
  which purpose is defined ONCE, in `app/modules/ledger/account_rules.py`
  (`ACCOUNT_USES`). The API returns it as `AccountOut.usable_for`; portal
  pickers filter on that through `<GlAccountSelect use=… />` and never on
  `account_type` or codes. A new ledger picker = a new `AccountUse`.
- Services that take a ledger account from an operator call
  `LedgerService.require_usable_account` / `require_usable_code` before posting,
  after the idempotency check. The manual journal is the one form that offers
  every account.
- `purpose IS NULL` = an account nobody classified; it is judged on its type
  alone. The portal always asks for a purpose.
- Operators never type codes or references: account codes
  (`ledger/numbering.py`), fee type codes (from the name) and manual journal
  references (`JV-YYYYMM-NNNNNN`) are assigned by the API when left out.
- A write-off with no account named uses the loan's own loan-loss account, else
  the only `loan_loss_expense` account. Never default to a hard-coded code.

## Reversal contracts (do not violate)

- A payment (savings deposit or withdrawal, share purchase, fee payment, loan
  repayment) is taken back only by the `transactions.reverse` operation:
  `ReversalService.request` (`POST /reversals`, `reversals.request`) and its
  executor (`reversals.approve`). Its amount for the two-approver rule is the
  recorded one, never the payload's. Manual journals are corrected with another
  journal.
- `journal_entries.reversal_of_id` is the ONLY record that something was reversed;
  its unique constraint is what makes "once only" hold. The original row never
  changes. Lists work out `reversal` / `can_reverse` from it.
- Each owning module has `check_reversal` and `reverse`. Both lock the row that owns
  the payment first (savings account, share account, fee assessment, loan), because
  the app role can't lock append-only rows. "Can't be done" raises `CannotReverse`
  (an `ExecutionBlocked`): nothing is saved and the request stays pending.
- Savings and shares are reversed by a row of the opposite type; fee collections and
  loan repayments by a row with negative amounts, so sums stay right. Never filter
  on `amount > 0` or count these rows without thinking of reversals.
- `SavingsService.record_reversal` is the one path by which fees and credit put
  savings back after a reversal.
- Only a loan's latest standing repayment can be reversed. It restores the balance,
  the schedule, the status and the guarantors' holds; a write-off, recovery or new
  schedule since then, or a guarantor who can't cover the hold any more, refuses it.
- `auto_collect` never takes a fee again once one of its payments was reversed: staff
  collect it by hand.
- Entries are dated the day they are approved; the ledger has no closed periods.
- Members see both entries, never the reason or a waiting request.

## Fees module contracts (do not violate)
- Fees module never writes to journal tables directly. Always via LedgerService.
- Fees module never mutates savings balances directly. Always via SavingsService.system_debit/system_credit.
- FeeAssessmentService.assess() is the only path to creating assessments. Never insert FeeAssessment rows directly.
- Assessment amount is snapshotted at creation. Changing fee_type.amount never retroactively changes assessed rows.
- system_debit and system_credit are not callable from HTTP routes (app/modules/*/api.py). CI should enforce this.
- Every savings_transactions row with source_module IS NOT NULL must also have source_id populated.
- Scheduled fees charge nobody until a SACCO admin confirms `fee_types.charging_starts_on`
  (`ScheduledFeeService.confirm`, the only writer besides the switch-off below); the daily job
  skips a NULL or future date. New and seeded scheduled fees start unconfirmed: never default
  the date. Switching a fee off clears it, so switching it on again needs a new confirmation.
  The preview and the job share `members_due`; keep it that way. Periods follow the yearly
  date, not the start date: a member is due when nothing covers them past the period's start,
  so at most one charge per period, on the scheduled day.
- **Waivers.** A fee or a loan penalty is forgiven only by the `fees.waive` operation:
  `FeeWaiverService.request` (`POST /fees/assessments/{id}/waive`, `fees.waive_request`) and
  its executor (`fees.waive_approve`). It waives exactly what is owed at approval, and is
  refused when that is more than the request said; what was paid stays paid. The ledger entry
  uses the accounts of the original charge (debit income, credit receivable), and a penalty's
  lines carry the loan. `waived_amount` is what was forgiven, never `amount`: reports and
  statements must use it. `lock_assessment` comes first, as for payments and reversals. A
  waiver is final, and payments of a waived fee can't be reversed. `auto_collect` leaves a fee
  alone while its waiver waits. Members see the amount and the date, never the reason.
- Partial collection is a first-class outcome, not an error. Callers must handle shortfall_amount > 0 explicitly.
- System-initiated debit/credit: maker-checker is on the originating operation (e.g., assessment), not the financial movement.

## Credit module contracts (do not violate)
- Loan balance snapshot (`loans.outstanding_principal`, `accrued_interest`, `accrued_penalties`,
  `total_paid_principal`, `total_paid_interest`, `total_paid_penalties`, `total_written_off`) is
  the authoritative source for operational balance queries. GL is authoritative for
  accounting reports. The two are reconciled nightly by `reconcile_loan_snapshots`.
- All snapshot updates happen inside `app/modules/credit/services/` in a single transaction
  with the matching GL post. No other code path may UPDATE the snapshot columns.
  CI enforces this by parsing the code (`scripts/check_snapshot_writes.py`, run by
  `scripts/check_snapshot_writes.sh`). Background jobs write through `LoanSnapshotService`.
- Every `journal_line` produced by a credit operation must carry `sub_ledger_type='loan'`
  and `sub_ledger_id=loan.id`. Lines without `sub_ledger_id` are not queryable in the
  loan sub-ledger.
- **Flat interest is owed in full from payout.** Disbursement books it once and sets
  `accrued_interest` to the same amount; nothing accrues later. Repayments of a flat
  loan pay the oldest installment first, interest then principal in each
  (`_split_by_installment`); a reducing-balance loan pays all accrued interest first.
  Early payoff takes the whole interest. New terms spread what is still owed over the
  new installments and never add interest. For both methods the interest receivable of
  a loan equals its `accrued_interest`; `scripts/check_loan_interest.py` (read only)
  lists loans where it doesn't.
- Loan penalties are fees. The only penalty record is `fee_assessments` with
  `target_type='loan'` and its `fee_collections`. `accrued_penalties` and
  `total_paid_penalties` are worked out from them (`LoanSnapshotService.refresh_penalties`)
  in the transaction that charges, collects, waives or takes back a penalty. Never add to or
  subtract from them, and never update them from an event: that is what left them at zero.
  - Lock the loan first, then the penalty (`lock_assessment` does), then savings.
  - A repayment pays interest, then principal, then penalties, oldest first. It credits each
    penalty's own receivable account and writes a `loan_repayment` collection against its one
    journal entry (`LoanPenaltyService`). Such a collection is reversed only with the repayment.
  - Only a `disbursed` or `in_arrears` loan can be charged. A loan closes through
    `close_if_settled` only, so never with a penalty unpaid; taking back a penalty payment
    reopens it. A write-off, a recovery and new terms leave penalties alone.
  - Nothing charges penalties by itself: staff do, under Fees. A penalty's receivable account
    may not be the loan's principal or interest account.
- Loan write-off is the only operation that decreases `outstanding_principal` without a
  member payment. It requires maker-checker with quorum=2 above the product's
  `write_off_threshold`. At or below it, someone who may approve write-offs
  posts it at once; anyone else's becomes a request needing one approval.
- A payout is always a request (`credit.disburse_loan`):
  `POST /credit/loans/{application_id}/disburse` answers 202 and only the executor
  calls `disburse`. One open request per application.
- `SavingsService.record_external_credit` and `record_external_debit` are the only permitted
  paths for the credit module to create savings transaction rows. Never call savings
  `system_debit`/`system_credit` from the credit module.
- The fees module may call only these in the credit module: `CreditQueryService`'s
  `find_loans_eligible_for_fee`, `borrower_of` and `loan_references`, and
  `LoanSnapshotService`'s `lock` and `refresh_penalties`. The credit module settles penalties
  only through `LoanPenaltyService` (`app/modules/fees/penalties.py`).
- Disbursement payout account: `member_savings` credits the savings product's
  liability GL and writes an `EXTERNAL_CREDIT` savings row in the same
  transaction; `disbursement_account_id` is the borrower's savings account
  (NULL → their only account; none/several → refused). The person requesting the payout
  may supply `disbursement_account_id` on `POST /credit/loans/{id}/disburse`
  ONLY when the application has none (member-submitted applications never do);
  an account approved with the application can never be changed there.
  Repayment from savings must debit that product's liability GL, fit the
  lien-aware available balance, and never take an overpayment.
- Direct execution paths for `credit.write_off` (below `write_off_threshold`) and
  `credit.approve_application` are registered via `@approval_executor` in
  `app/modules/credit/executors.py`. Do not add alternate execution paths.

## Credit module v1b contracts (do not violate)
- Guarantor lien balance is always computed as SUM(current_lien WHERE is_active=true)
  from loan_guarantor_liens. Never cache this value outside a transaction.
- SavingsService.get_available_balance() must always subtract active liens before
  returning a withdrawable balance. Never bypass this for guarantors.
- Lien mutations (place_liens, adjust_liens, release_liens, reactivate_liens) must
  happen in the same DB transaction as the triggering financial operation (disbursement,
  repayment, write-off, recovery). Never update liens in a separate transaction.
- **Guarantors come first.** A product with `required_guarantors` N pays out only
  when exactly N accepted, active members each have free savings (balance less
  all active liens) covering their share. `GuarantorService.check` is the only
  place this is judged: `require_ready` runs in the approval executor and again
  in `disburse`, where it locks the savings accounts (in id order) before any
  money moves. Shares come from `split_shares` and always sum to the principal.
  A failure raises `ExecutionBlocked`: nothing is recorded and the request stays
  pending. Withdrawals, repayments from savings and payouts lock the savings
  account before reading its available balance; new code must too. Known gap:
  fee collection (`system_debit`) neither locks nor respects liens.
  The portal shows `GET /credit/applications/{id}/guarantor-check` (staff only)
  and never works the rule out itself.
- An approved application that can't be paid out (a guarantor left, say) is called
  off with `LoanApplicationService.cancel`, with a reason (`loans.prepare` or
  `loans.approve`). It
  posts nothing and locks the row the payout locks, so only one of them happens.
- A declined guarantor can be replaced only while the application waits for a
  decision; the declined row stays. `required_guarantors` can't change while the
  product has applications waiting for a decision or a payout.
- Payroll batch lines are applied one per commit. A failed line records status=error
  and does NOT roll back successfully applied lines.
- Restructuring never deletes installment rows. Mark is_superseded=true and write new rows.
- Write-off recovery does not require maker-checker. The cash receipt is the authorizing event.
- WeasyPrint is the only permitted PDF renderer in this module. Do not add alternative
  PDF libraries.

## Billing module contracts (do not violate)

- All billing tables live in the `platform` schema. The tenant schema never
  sees billing state. The only tenant-schema impact is *behaviour* (the
  subscription gate middleware in `get_tenant_session` — SP04 — rejects
  requests against suspended/cancelled tenants).
- `platform.subscriptions.status` is the authoritative subscription state.
  `platform.tenants.subscription_status` is a **denormalised** copy read by
  the request-time middleware. Every `SubscriptionService` transition writes
  BOTH rows in the same DB transaction. No other code path may update either
  column directly. CI should enforce that no service or executor outside
  `app/platform_/billing/services/` mutates `subscriptions.status` or
  `tenants.subscription_status`.
- `SubscriptionService.assign()`, `cancel()`, `reactivate()`,
  `transition_to_past_due()`, `transition_to_suspended()` are the only
  permitted state-transition methods. Direct `UPDATE platform.subscriptions
  SET status = ...` is forbidden.
- Money is `Numeric(19, 4)`. UGX-only in v1; the `currency` columns exist
  for forward compatibility but no code may key off them yet.
- `PaymentProcessor` interface lives in `app/platform_/billing/processors/base.py`.
  `OfflineProcessor` is the only concrete implementation in v1.
  `FlutterwaveProcessor`, `StripeProcessor`, `MobileMoneyProcessor` are
  intentional stubs — instantiating them raises `NotImplementedError`. Do not
  remove them; the module graph is part of the contract.
- `OfflineProcessor.initiate()` is a pure function — it never writes to the
  database. All DB writes for a payment happen in `PaymentService` (SP03),
  invoked via the maker-checker executor in SP04.
- Plan term snapshotting is intentionally NOT implemented in v1. Subscriptions
  reference plans by FK. If plan pricing changes, historical subscriptions
  reflect the new pricing on read. CLAUDE.md rule 10 (snapshotting product
  terms) applies to loans/savings; billing plans are explicitly out of scope.
  Add snapshot columns to `subscriptions` if regulatory audit later requires it.
- Maker-checker for `billing.record_payment`, `billing.void_invoice`,
  `billing.cancel_subscription` is wired in SP04 via `@approval_executor`.
  Direct calls to `PaymentService.confirm` / `InvoiceService.void` /
  `SubscriptionService.cancel(cancel_at_period_end=False)` are only allowed
  from the maker-checker executor module, never from HTTP route handlers.
- Invoice numbers are issued via per-year Postgres SEQUENCE named
  `platform.invoice_seq_YYYY`. Format: `INV-YYYY-NNNNNN` (6-digit
  zero-padded). New yearly sequences are created lazily by the
  `platform.next_invoice_seq_value(year)` SECURITY DEFINER function
  (platform migration 017) — the app role cannot create objects; do not
  hand-roll numbers.
- `InvoiceService.generate_for_subscription()` is the only path to
  creating an Invoice row. Direct `Invoice(...)` instantiation outside
  the service is forbidden. The function is idempotent on
  `(subscription_id, billing_period_start)`.
- v1 invoice line generation is **base price only** — one
  `InvoiceLineItem` per invoice with `quantity=1`, `unit_price =
  plan.base_price`. Per-user and per-member billing lines are
  intentionally out of scope; they would be zero-amount rows anyway
  because all v1 plans default both prices to 0. Implementations may
  add multi-line generation when a real-world plan requires it.
- `InvoiceService.void()` only voids invoices with `amount_paid = 0`.
  Voiding a partial/paid invoice is forbidden in v1; the caller must
  reverse payments first (payment reversal is post-launch work).
- `PaymentService.record()` is the only path to creating a Payment row.
  The function is idempotent on `idempotency_key` (DB-enforced via
  `uq_payments_idempotency_key`). Callers must supply a key ≥ 8 chars
  long (validated by `PaymentRecordIn`).
- `PaymentService.confirm()` is the only path to flipping a pending
  Payment to `confirmed` and applying the amount to the parent invoice.
  Self-approval (maker == checker) is rejected at the service level.
- `PaymentService.reject()` is the only path to flipping pending →
  rejected. Rejection reason is captured in the audit log (SP04
  executors write the entry), not on the Payment row.
- Overpayment is rejected: `confirm()` raises `OverpaymentRejected`
  if `amount_paid + new_amount > amount_total`. Partial payments are
  supported; the invoice transitions to `partial` until cumulative
  payments equal the total.
- The maker-checker executors live in `app/platform_/billing/executors.py`:
  `billing.confirm_payment`, `billing.void_invoice`, `billing.cancel_subscription`.
  These are imported at app startup via `app/main.py` so the
  `@approval_executor` decorators register on boot. Do not remove the
  startup import — the registry is empty without it.
- Platform-scoped approval requests (created by `billing.*`, `platform_user.update_sensitive`,
  `tenant.retry_provisioning`, and future platform-scoped operations) are approved,
  rejected, listed, and cancelled via the `/platform/approvals/*` router in
  `app/modules/maker_checker/platform_api.py`. The tenant-scoped `/approvals/*`
  router in `app/modules/maker_checker/api.py` handles tenant-scoped requests
  only and does NOT see platform.approval_requests rows. `ApprovalService` is
  schema-agnostic — it picks the right model based on
  `session.sync_session.info["is_platform"]`, set by `get_platform_session`.
  Both routers reuse the same `SubmitApprovalRequest` / `ApprovalRequestOut` /
  `ApprovalActionRequest` / `RejectRequest` Pydantic schemas.
- There is no `billing.record_payment` executor. The maker action creates
  `Payment(status=pending)` + `ApprovalRequest(operation_type='billing.confirm_payment')`
  in one transaction (SP05 API). The checker's approval triggers the
  `billing.confirm_payment` executor, which calls `PaymentService.confirm()`.
- Payment rejection is paired at the API layer (SP05): the rejection endpoint
  calls `ApprovalService.reject(...)` and `PaymentService.reject(...)` in the
  same DB transaction. There is no rejection executor — `ApprovalService.reject()`
  alone would leave the `Payment` row stuck in `pending`.
- All billing executors are idempotent. They check the target row's status
  first and return success if already in the post-execution state. This
  protects against duplicate `ApprovalService.approve()` invocations from
  retries or beat-job interactions.
- The subscription gate runs inside `get_tenant_session` (in `app/core/db.py`)
  after schema resolution. It runs a single LEFT JOIN query
  (`platform.tenants` ⋈ `platform.subscriptions`) per request — fresh from
  Postgres, not cached. Schema_name continues to use the 5-minute Redis cache.
- Gate HTTP semantics are fixed contracts:
  `pending | trialing | active` → allow.
  `past_due` within `grace_period_ends_at` → allow.
  `past_due` past grace → **402 Payment Required**.
  `suspended | cancelled` → **403 Forbidden**.
  Changing any of these requires coordination with the Phase 2 admin portal.
- The gate applies to ALL tenant-scoped requests including GETs.
  `get_platform_session` is NOT gated — operators must be able to manage
  tenants in any state.
- Hard cancellation (`SubscriptionService.cancel(cancel_at_period_end=False)`)
  is only callable from the `billing.cancel_subscription` executor and from the
  `tenant.cancel` offboarding executor (Phase 7), which has already cleared
  quorum-2 maker-checker. Direct calls from HTTP handlers are forbidden. Soft
  cancellation (`cancel_at_period_end=True`) does not require maker-checker.
- HTTP API surface lives in `app/platform_/billing/api.py`, exposing two
  routers: `platform_router` at `/platform/billing/*` and `tenant_router`
  at `/billing/me/*`. Both are mounted from `app/main.py`. Do not add
  billing endpoints outside this file.
- `POST /platform/billing/invoices/{id}/payments` creates `Payment(pending)`
  and the matching `ApprovalRequest(operation_type='billing.confirm_payment')`
  in one DB transaction. The maker calls this; the checker approves via
  the generic `/maker-checker/approval-requests/{id}/approve` endpoint or
  rejects via `/platform/billing/payments/{id}/reject` (paired rejection).
- `POST /platform/billing/payments/{id}/reject` is the ONLY way to reject
  a pending payment. It pairs `ApprovalService.reject()` +
  `PaymentService.reject()` in one transaction. Using the generic approval
  reject endpoint alone leaves the Payment row stuck in 'pending'.
- `POST /platform/billing/subscriptions/{id}/cancel?mode=at_period_end`
  is a direct call (no maker-checker — soft cancel, reversible until period
  end). `?mode=immediate` goes through the maker-checker executor.
- `POST /platform/billing/invoices/{id}/void` always requires maker-checker.
  There is no direct void endpoint.
- Invoice PDFs are rendered on-demand at GET time via WeasyPrint. The
  template lives at `app/platform_/billing/templates/invoice.html`.
  `Invoice.pdf_storage_key` is reserved for a future caching layer and
  stays NULL in v1.
- Tenant-facing endpoints (`/billing/me/*`) read from the platform schema
  but enforce ownership in the handler via `tenant_id == current_user.tenant_id`.
  Cross-tenant access returns 404 (not 403) to avoid leaking row existence.
- `PaymentService.confirm()` accepts `confirmed_by: UUID | None`. The
  `billing.confirm_payment` executor calls it with `None` because
  `ApprovalService.approve()` has already enforced maker != checker.
  Direct callers (tests, scripts) should still pass the actual user UUID.

## Ops module contracts (Phase 4 — do not violate)

- Backup telemetry lives in two `platform`-schema tables. `OpsService`
  (`app/platform_/ops/service.py`) is the ONLY app-side writer of
  `platform.backup_verifications` (it inserts the `requested` row on a portal
  "Verify now"). `platform.backup_runs` is written EXCLUSIVELY by the backup
  container's scripts (`infra/backups/scripts/`) via psql — the app reads
  `backup_runs`, never writes it. Do not add app code that INSERTs/UPDATEs
  `backup_runs`, and do not write `backup_verifications` outside `OpsService`.
- The three `/platform/ops/backups*` endpoints (`app/platform_/ops/api.py`,
  prefix `/platform/ops`) are `CurrentSuperuser`, direct actions (NO
  maker-checker — a restore drill touches no live data). `POST
  .../backups/trigger-verification` is idempotent-by-conflict: it returns
  **409** while any verification row is `requested` or `running`
  (`VerificationInProgress`). Do not add a force/bypass parameter.
- The backup pipeline lives entirely in `infra/backups/` and runs against MinIO
  locally; production is a `pgbackrest.conf` credential/endpoint swap plus the
  systemd timers (`infra/backups/systemd/`), NOT a code change. The pgBackRest
  binary and the S3 / cipher credentials never enter the app image — the app
  only ever reads the two telemetry tables.
- The restore-verify drill (`infra/backups/scripts/restore-staging.sh`) is the
  source of truth that backups are recoverable: it restores into a throwaway
  cluster and asserts `platform.platform_users >= 1` (never `tenants`, which can
  be zero). A `passed` `backup_verifications` row is the signal the portal
  surfaces (`/platform/operations/backups`, superuser). Recovery procedures are
  documented in `docs/runbooks/` — arbitrary-timestamp PITR is a runbook
  procedure, not an API surface.
- pgBackRest never runs as root and is invoked via the postgres container
  (`docker exec -u postgres`) locally / on the DB host in prod. Do not add a
  path that runs pgBackRest from the app process or as root.

## Observability contracts (Phase 5 — do not violate)

- `configure_observability()` (`app/core/observability/instrument.py`) is the
  ONLY place `logfire.configure()` is called. It is idempotent (module-level
  `_configured` guard) — safe to call more than once (API lifespan, Celery
  worker init, Celery beat init all call it). Do not call `logfire.configure()`
  directly from anywhere else.
- Scrubbing has TWO paths in `app/core/observability/scrubbing.py`, each with
  its own keyset and redaction marker:
  - **structlog** (`scrub_event_dict`) redacts keys substring-matching
    `SCRUB_KEYS` to `[scrubbed]`.
  - **Logfire spans/logs** redact **Logfire's built-in defaults ∪
    `SCRUB_EXTRA_PATTERNS`** to `[Scrubbed due to '…']`, wired via
    `logfire.ScrubbingOptions(extra_patterns=SCRUB_EXTRA_PATTERNS)`. There is
    **NO callback** — a value-returning callback un-redacts Logfire's own
    matches (cookie/jwt/authorization/…), so it is forbidden. `extra_patterns`
    only ADDS to the defaults; it never disables them.
  Both keysets include `actor_label` (the audit-trail display label carrying a
  user's email) and the financial/identity keys (`member_number`,
  `account_number`, `card_number`, `passport`, `routing_number`). Adding a
  field that could carry PII/secret means adding it to the matching keyset —
  do not hand-roll a separate redaction path, and never add an un-redacting
  callback.
- URL query strings and captured endpoint arguments are hardened at the
  FastAPI instrumentation, NOT the keysets — Logfire's `SAFE_KEYS` never
  scrubs `http.url` / `url.full` / `url.query` / `http.target`.
  `logfire.instrument_fastapi()` is called with
  `server_request_hook=_strip_query_server_request_hook` (drops the `?…` query
  off the URL attributes) and
  `request_attributes_mapper=_drop_request_arguments` (returns `None`, so the
  operator-typed `fastapi.arguments.*` values are never recorded). Both live in
  `app/core/observability/instrument.py`. Do not remove either.
- No code sends member PII or secrets to spans, logs, or metrics. SQL bind
  parameters are never captured (`logfire.instrument_sqlalchemy(enable_commenter=False)`,
  SDK default) and HTTP request/response bodies/headers are never captured
  (`logfire.instrument_fastapi()` SDK defaults — no header/body capture
  enabled). Monetary amounts are intentionally NOT scrubbed — they are not
  identifying without the PII fields that are already scrubbed, and they are
  needed for debugging financial flows.
- `send_to_logfire` is token-gated (`LOGFIRE_TOKEN` must be set) and is
  ALWAYS off during any pytest run or when `APP_ENV=test`, regardless of
  token presence — this is enforced in two layers: `resolve_config()`
  (`app/core/observability/config.py`) treats `APP_ENV=test` as `send=False`,
  and `configure_observability()` additionally checks
  `PYTEST_CURRENT_TEST in os.environ` as a belt-and-suspenders guard so a
  test that sets `APP_ENV=staging`/`production` still can't leak telemetry.
  Do not remove either guard.
- Span attributes come from `bind_actor_context()` (`app/core/observability/context.py`),
  which binds ALL kwargs to structlog contextvars (so `AuditableMixin` still
  sees everything for the audit trail) but sets only a safelist
  (`_SPAN_SAFE_KEYS = {actor_type, actor_id, tenant_schema, impersonation_id,
  request_id}`) as span attributes. `actor_label` (email) is deliberately
  excluded from the span-safe list — it is bound to structlog contextvars
  only and must never become a span attribute. Do not add a new key to
  `_SPAN_SAFE_KEYS` without confirming it can't carry PII.
- Metric names are `sacco_`-prefixed (`app/core/observability/metrics.py`).
  Labels are statuses/ids/currencies/report_type/schema only — never PII,
  member ids, or emails. Business gauges (`sacco_tenants_total`,
  `sacco_subscriptions_total`, `sacco_subscriptions_mrr`,
  `sacco_invoices_outstanding`, `sacco_backup_age_seconds`,
  `sacco_wal_archive_failing`, `sacco_outbox_queue_depth`,
  `sacco_loans_total`) are emitted ONLY by
  `emit_business_metrics_gauges` / `record_business_gauges` on the
  observability beat schedule — no other code path pushes these gauges.
  `sacco_subscriptions_mrr` counts only `active`+`trialing` subscriptions,
  matching the `dashboard-stats` MRR convention documented under the
  Platform_ module contracts above. The remaining seven metrics
  (`sacco_auth_login_attempts_total`, `sacco_outbox_publish_duration_seconds`,
  `sacco_outbox_dead_lettered_total`, `sacco_report_materialize_duration_seconds`,
  `sacco_report_last_run_timestamp`, `sacco_maker_checker_decisions_total`,
  `sacco_maker_checker_self_reject_total`) are thin additive counters/
  histograms instrumented directly at their call sites (outbox worker,
  maker-checker service, reporting beat, the three auth services). See
  `docs/metrics-catalogue.md` for the full catalogue (type, labels, source)
  cross-checked against `metrics.py`.
- Golden signals (request rate, HTTP error rate, latency percentiles) are
  NOT custom metrics — they come entirely from Logfire's auto-instrumented
  FastAPI spans (`logfire.instrument_fastapi()`). Do not add a duplicate
  custom counter/histogram for these; query span data directly.
- Dashboards and alerts live in Logfire, not the admin portal. Committed
  in-repo definitions are the source of truth for what to (re)create in a
  live Logfire project at deploy time: `infra/observability/logfire/dashboards/`
  (8 dashboards) and `infra/observability/logfire/alerts/` (14 alert
  definitions, 9 backed by real telemetry + 5 staged/`"source":
  "unavailable"` placeholders documenting exactly what instrumentation is
  missing — `/readyz` 503 detection, DB connection-pool exhaustion, a
  general non-reporting beat-task-missed heartbeat, approval pending-age,
  and the Phase 7 offboarding-archive-stuck backlog). The 8th
  real-telemetry alert is the Phase 6
  `rate-limit-block-rate.json` (`sacco_rate_limit_blocks_total`); the 9th
  is `wal-archive-failing.json` (`sacco_wal_archive_failing`, read from
  `pg_stat_archiver` — a failing state, never an archive age). Alerts are
  **email-only** in v1 — no Slack/Discord/Opsgenie
  channel. Applying these definitions to a live Logfire project (via the
  Logfire MCP or web UI) happens at deploy time; it is NOT wired into the
  admin portal and is NOT an API surface. See `docs/observability-runbook.md`
  for the full apply-at-deploy-time procedure and `docs/alert-runbooks/` for
  the per-alert response runbook.

## Rate limiting contracts (Phase 6 — do not violate)

- **Enforcement is a single HTTP middleware** (`RateLimitMiddleware` in
  `app/core/rate_limit/middleware.py`), wired in `app/main.py` to run inside
  `request_id_middleware` (a 429 still carries `X-Request-ID`) but before
  routing/auth deps. It is the ONLY enforcement path. Do not add per-route
  limit checks. `RATE_LIMIT_ENABLED` (default `true`) short-circuits it to a
  pure pass-through when false.
- **Identity is verify-only** (`derive_identity`). The JWT signature + `exp`
  + `aud` are verified, and a valid token keys the request `u:<audience>:<sub>`.
  The session/JTI revocation check is deliberately NOT done here — it stays in
  the auth dependencies. An invalid/absent token keys on the trusted client IP
  (`ip:<addr>`). Do not add the jti/session check to the limiter.
- **Client IP** derives from the left-most `X-Forwarded-For` hop when
  `RATE_LIMIT_TRUSTED_PROXY` is on (default), else the socket peer. Never trust
  `X-Forwarded-For` without a trusted proxy in front. One address has one
  spelling (`normal_ip`): IPv4 written as IPv6 becomes plain IPv4.
- **Fail-open, always.** Any Redis error in the bucket path allows the request,
  sets `sacco_rate_limit_redis_health=0`, and WARN-logs. The limiter must never
  fail closed. A spike in `sacco_rate_limit_blocks_total` means the limiter is
  working; `redis_health=0` is the outage signal.
- **The token bucket is one atomic Redis Lua `EVAL`**
  (`redis_bucket.lua` via `bucket.py:check_bucket`). No check-then-set in
  Python. The read-only per-tenant live view uses `peek_remaining_many`
  (pipelined `HMGET` + Python-side refill), NOT `check_bucket(cost=0)` — the
  Lua HSET+EXPIREs unconditionally, so a `cost=0` call would materialise a
  bucket per user on every admin page load.
- **Metric labels are `{policy, audience}` only** — never `user_id`, member
  ids, or emails (Phase-5 metric contract). The two instruments
  (`sacco_rate_limit_blocks_total`, `sacco_rate_limit_redis_health`) are
  emitted only by the middleware; see `docs/metrics-catalogue.md`.
- **Per-plan overrides are the ONLY override mechanism** — a
  `rate_limit_overrides` map under `subscription_plans.features` JSONB
  (`{policy_name: {limit?, window_seconds?}}`), applied by `resolve_policy`
  for `tenant`/`member` audiences, Redis-cached 300s. No per-tenant ad-hoc
  overrides, no migration, no new table. `anonymous`/`platform` audiences
  never carry overrides.
- **429 body/headers are fixed:** `{"detail": "Rate limit exceeded",
  "retry_after": N}` + `Retry-After` + `X-RateLimit-{Limit,Remaining,Reset}`;
  2xx responses carry the `X-RateLimit-*` triple.
- The default policy table lives in `app/core/rate_limit/policies.py`
  (`_RULES`, exposed read-only via `list_default_policies` /
  `list_authenticated_policies`). The read-only operator surface is
  `GET /platform/rate-limits*` (`CurrentAdmin`, `app/platform_/rate_limits/`)
  + the portal page at `/platform/settings/rate-limits`; these are
  observability only and cannot change any limit. Full reference:
  `docs/rate-limit-policies.md`.

## Tenant offboarding contracts (Phase 7 — do not violate)

- `OffboardingService` (`app/platform_/tenants/offboarding_service.py`) is the
  ONLY writer of `tenants.lifecycle_state`, `cancelled_at`, `read_only_at`,
  `archived_at`, `hard_deleted_at`, `retention_hold_until`, and the ONLY
  inserter of `tenant_lifecycle_events`. This extends the existing "only
  `TenantService`/`SubscriptionService` mutate tenant columns" rule.
- Offboarding **NEVER** sets `is_active = false`. `_resolve_tenant_schema`
  filters `is_active = true`; a `read_only` tenant must stay resolvable so GETs
  reach the gate. Access is governed by `lifecycle_state`, not `is_active`.
- `subscription_status` stays owned solely by `SubscriptionService`.
  Offboarding `cancel` stops billing via
  `SubscriptionService.cancel(cancel_at_period_end=False)` in the same
  transaction; it never writes `subscription_status` directly. (Billing
  hard-cancel is now callable from the `tenant.cancel` executor too — see the
  billing contract amendment.)
- The read_only gate (`_check_offboarding_gate` in `app/core/db.py`) runs
  BEFORE the subscription gate and is method-aware: `read_only` allows
  GET/HEAD/OPTIONS and 403s writes; `cancelled`/`archived`/`hard_deleted` 403
  everything. `get_platform_session` is NOT gated.
- Maker-checker: `cancel` → `tenant.cancel` executor, **quorum 2**, superuser.
  `restore` and `extend-retention` are direct, superuser. `restore` is refused
  (409 `OffboardingError`) once `archive_checksum IS NOT NULL` (physically
  archived). These four endpoints + `GET .../lifecycle` (support+) and the
  `?lifecycle_state=` list filter are the ONLY offboarding HTTP surfaces.
- Time-based transitions are three daily beat sweeps
  (`app/platform_/tenants/beat.py`, 00:00/00:30/01:00 UTC) calling the
  `OffboardingService.sweep_*` methods. Windows are settings
  (`OFFBOARDING_READ_ONLY_DAYS=7`, `OFFBOARDING_ARCHIVE_DAYS=83`,
  `OFFBOARDING_HARD_DELETE_DAYS=2555`); per-tenant deviation only via
  `retention_hold_until`.
- Each transition (cancelled/read_only/archived/restored — NOT hard_deleted)
  publishes a platform-outbox event; `notifications.offboarding_consumer`
  bridges it to tenant-admin feeds (mirror of `billing_consumer`). Notices
  only — no secrets/PII.
- **Physical archival (pg_dump → age-encrypt → upload → DROP SCHEMA) is
  infra-side only** (`infra/offboarding/`, nightly systemd). The app sets
  `lifecycle_state='archived'`; the pipeline is the ONLY code that DROPs a
  tenant schema and the ONLY writer of `archive_storage_key`/
  `archive_size_bytes`/`archive_checksum`. No `pg_dump`, `age`, S3 client, or
  `DROP SCHEMA` in app code. Restoring a physically archived tenant is a manual
  runbook, not an API surface. Full reference: `docs/tenant-offboarding.md`.

## Exports module contracts (Phase 8 — do not violate)

- `MemberExportService` (`app/modules/exports/service.py`) is the ONLY writer of
  `member_exports`. `request()` is idempotent on `idempotency_key` (DB unique)
  and audits a `create` row; `cancel()` acts on `queued` rows only (else 409 /
  `ExportStateError`).
- The `exports.process_export_queue` beat (60s) is the ONLY code that transitions
  `queued → processing → ready/failed`; `exports.expire_old_exports` (daily) is
  the ONLY writer of `expired` (+ nulling `file_bytes`). Both mirror the
  notifications beat: per-schema `SET LOCAL search_path`, `FOR UPDATE SKIP
  LOCKED`, per-schema failure isolation. Render failure is a first-class outcome
  (`failed` + `failure_reason`), never an unhandled raise.
- Renderers (`renderers.py`) are PURE `(export_type, format, context, watermark)
  -> (bytes, file_name, mime)` — no DB, no I/O. Every artifact carries the
  confidentiality watermark. CSV/XLSX flatten each section into primitive
  columns; raw object reprs are a contract violation. `openpyxl` is the sanctioned
  xlsx writer; WeasyPrint (via the reporting template) is the only PDF path.
- Storage is Postgres `bytea` behind the `ExportStorage` protocol
  (`PostgresExportStorage`); the protocol is the seam for a future object store.
- Exports consumes `reporting`'s `MemberStatementService` only — NO cross-module
  model imports (rule 2).
- Download is AUTHENTICATED in v1 — there is no signed/shareable URL. The portal
  downloads via the `/api/exports/{id}/download` and `/api/member/exports/{id}/
  download` Next proxies (Bearer kept server-side); the API writes a `download`
  audit row and streams the stored `Content-Type`/`Content-Disposition`. Download
  before `ready` → 409.
- The member router (`/member/exports/*`) is ALWAYS scoped to the current member;
  cross-member access → **404**, never 403. The operator router (`/exports/*`)
  gates on `reports.export_member`. Notifications (`member_export_ready/_failed`)
  carry no PII/secrets — context is `{export_type, export_id, status_path}` only.
- Artifacts are retained `RETENTION_DAYS` (30); expiry nulls the payload but keeps
  the row + audit trail. Full reference: `docs/data-portability.md`.

## Security module contracts (Phase 9 — do not violate)

- `SecurityHeadersMiddleware` (`app/core/security/headers.py`) is the ONLY
  place response security headers are set, and it stays OUTERMOST in the
  middleware stack (registered last in `app/main.py`) so 429s, errors and
  every other response carry them. Always: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Permissions-Policy` (geolocation/camera/
  microphone/payment off), CSP. `Strict-Transport-Security` only when
  `APP_ENV=production`.
- The CSP is `default-src 'none'; style-src 'unsafe-inline'; frame-ancestors
  'none'; base-uri 'none'`. The `style-src 'unsafe-inline'` carve-out exists
  because the API's own HTML (WeasyPrint/HTML report and statement renders
  viewed directly) uses inline styles. The API serves no scripts, so it
  stays low-risk. CSP is skipped ONLY on the exact `/docs`, `/redoc`,
  `/openapi.json` paths outside production. In production those three
  routes are disabled entirely (`docs_url`/`redoc_url`/`openapi_url=None`).
  Do not re-enable them in production or widen the CSP skip.
- `scan_dependencies` (`app/platform_/security/beat.py`, daily 03:00 UTC) is
  the ONLY writer of `platform.dependency_scan_results`, and it is
  **Python-only** (`pip-audit` run in-process via `sys.executable -m
  pip_audit`). npm/pnpm scanning stays CI-only and is never mirrored into the
  app. Adding a Node toolchain to the backend image needs a deliberate new
  decision, not a quiet addition. `pip-audit` exits 1 when it finds
  vulnerabilities: exit 0 or 1 with valid JSON is a successful scan;
  anything else raises `ScanToolFailed` and records NO row (a failed scan
  never looks like a clean one).
- `pip-audit` findings carry no severity, so `dependency_scan_results` tracks
  a raw `vulnerability_count` + flattened `findings` JSONB only, never a
  severity breakdown, unless a future phase adds a secondary CVSS lookup.
  Advisory `description` text is external data: the portal renders it as
  plain text only (contract E).
- `/platform/security/*` (`app/platform_/security/api.py`): dependency scans
  and incident reads are `CurrentSupport`; incident create/update are
  `CurrentAdmin`, and `created_by_platform_user_id` always comes from the
  caller, never the body. Incident CRUD has NO maker-checker (it is a record,
  not a risky operation) but `SecurityIncident` uses `AuditableMixin`, so
  every change is audited. `SecurityService` is the only writer of
  `platform.security_incidents`. Severity (`low|medium|high|critical`) and
  status (`open|investigating|resolved|closed`) are DB CHECK constraints
  mirrored in `@sacco/schemas` and the `security_incident` StatusBadge map.
  The API cannot clear `resolved_at` (null = unchanged). The list endpoint
  is unpaginated (the portal pages client-side).
- `security-scan.yml`'s `python-audit` / `portal-audit` jobs BLOCK on any known
  vulnerability that `.github/audit-exceptions.json` does not list
  (`scripts/check_audit.py`). An exception names the package, the advisory ids
  and the reason; upgrade first, and never list an id just to get a pass.
  `dependency-review-action` also gates PRs.
- `fastapi` stays below 0.137 until the guard tests that walk `app.routes`
  (e.g. `tests/security/test_sacco_roles.py`) handle its nested routers: on a
  tree they would find no routes and pass without checking. The portal must
  resolve to ONE `nuqs` copy (the `@types/node` override in `admin/package.json`),
  or every table fails with "nuqs requires an adapter".
- `tests/security/test_cross_tenant_isolation.py` is the canonical
  isolation-regression suite (cross-tenant, cross-member, cross-audience:
  member self-service, exports, billing, search, notifications, approvals,
  impersonation shadows). New cross-tenant/cross-member surfaces add a case
  THERE, not just in their own module's tests, with a positive control so a
  404 can't pass because the route is broken. JWT-audience rejection cases
  live in `tests/modules/iam/test_dependencies.py`.
- Portal surfaces: `/platform/settings/security` is gated PER SECTION
  (signing keys = superuser via `platform.security.jwt_keys.read`, dependency
  scans = support+ via `platform.security.dependencies.read`);
  `/platform/security/incidents` (+ `[id]`) is support+ to read, and the
  create/update forms render only with `platform.security.incidents.write`
  (admin). Incident date/times are entered as a date + 24-h time in UTC;
  the form ↔ API conversion lives in `@sacco/schemas`.
- Security documentation lives in `docs/security/`: `threat-model.md` (STRIDE
  per bounded context + known gaps), `secrets-management.md` (inventory +
  manual rotation, including `JWT_KEK`; no vault yet), `incident-response-plan.md`
  (the incident log is the system of record), `launch-readiness-review.md`
  (go/no-go; the external pentest, tabletop, secrets vendor,
  field-encryption decision and CI gate flips are OPEN items there). Update
  the threat model when a new bounded context or trust boundary is added.
