# Threat model — STRIDE per bounded context

Status: Phase 9 internal-engineering slice, 2026-12-27. Input for the
external penetration test (see `launch-readiness-review.md`). Every
mitigation below names the contract (in `CLAUDE.md`) or code path that
implements it. Gaps we know about are listed as **Gap**. They are not
hidden, and each one is either tracked in the launch-readiness review or
accepted with a reason.

STRIDE: **S**poofing · **T**ampering · **R**epudiation · **I**nformation
disclosure · **D**enial of service · **E**levation of privilege.

## System-wide controls (apply to every context below)

| Control | Where |
|---|---|
| Tenant isolation by Postgres schema; schema resolved server-side and applied with `SET LOCAL search_path` | `app/core/db.py` (`get_tenant_session`) — architectural rule 6 |
| Three JWT audiences (`platform`, `tenant:<slug>`, `member:<slug>`), RS256, `aud` verified on every decode; session/JTI revocation checked in Redis on every request | `app/modules/iam/dependencies.py`, `app/platform_/auth.py` — IAM + member-auth contracts |
| Stub auth modes refused when `APP_ENV=production` | boot guard in `app/main.py` |
| Security headers on every response (nosniff, `X-Frame-Options: DENY`, Permissions-Policy, CSP, HSTS in production) | `app/core/security/headers.py` (outermost middleware) |
| `/docs`, `/redoc`, `/openapi.json` disabled in production | `app/main.py` |
| Rate limiting (token bucket, fail-open) before routing/auth | `app/core/rate_limit/` — Phase 6 contracts |
| Audit trail with before/after JSON for sensitive operations | `AuditableMixin`, architectural rule 8 |
| Telemetry scrubbing (PII/secret keys, URL query strings, request arguments never captured) | `app/core/observability/` — Phase 5 contracts |
| Isolation regression suite (cross-tenant, cross-member, cross-audience) | `tests/security/`, `tests/modules/iam/test_dependencies.py` |
| Dependency scanning: `pip-audit` + `pnpm audit` in CI, `dependency-review-action` on PRs, daily in-app `pip-audit` beat | `.github/workflows/security-scan.yml`, `app/platform_/security/beat.py` |

---

## core (tenancy, DB session, audit, outbox, maker-checker)

| | Threat | Mitigation |
|---|---|---|
| S | Client claims another tenant via `X-Tenant-Slug` | The slug only selects a schema; the tenant JWT's `aud="tenant:<slug>"` must match, so a token for tenant A is rejected on tenant B (`test_dependencies.py`). |
| T | Raw SQL escapes the tenant schema | Schema names are validated (`^tenant_[a-z0-9_]{1,40}$`) before being interpolated; tenant models declare no schema. |
| R | Maker approves their own request | DB trigger `trg_approval_actions_no_self_approval` (tenant migration 001) + `ApprovalService.approve()` rejection. |
| I | Events leak data across tenants | Outbox rows are written in the caller's schema/transaction; consumers check `processed_events` (core contracts). |
| D | Outbox backlog / poison messages | Dead-letter handling + `outbox-dead-letter-growth` alert. |
| E | Approvable operation executed directly | `@approval_executor` registry; direct execution paths are forbidden (core contracts). |

## platform_ (tenants, platform users, provisioning)

| | Threat | Mitigation |
|---|---|---|
| S | Forged platform identity | RS256 platform JWT, `aud="platform"`, session revocation check. |
| T | Direct mutation of tenant status/subscription columns | Only `TenantService`/`SubscriptionService`/`OffboardingService` write them (platform_ + offboarding contracts). |
| R | Untraceable tenant suspension | `tenant.suspend` goes through maker-checker; lifecycle events table. |
| I | Support staff see billing data | Billing reads need `CurrentFinance`; role hierarchy `superuser > admin > finance > support`. |
| D | Provisioning floods | Provisioning is async (202 + poll) and superuser-only. |
| E | Support escalates to admin | `get_current_platform_user_with_role(role)` at every route; portal gating is UX only (portal contract D). |

## iam (credentials, sessions, keys, password reset)

| | Threat | Mitigation |
|---|---|---|
| S | Credential stuffing / brute force | argon2id hashing; lockout after 5 failures in 15 min, 30 min lock (`auth_lockout_*`); login rate-limit policy. |
| S | Account enumeration | Generic 401 on login, with the same lockout and password work whether or not the account exists; `reset_request()` always returns `None` / 204. |
| T | Forged or replayed reset tokens | HMAC tokens (`APP_SECRET_KEY`), single-use JTI consumed in Redis, 15 min TTL (24 h when an admin adds or resets staff, or staff enable a member's access). |
| R | Untracked auth events | `write_platform_auth_event` / `write_tenant_auth_event` / `write_member_auth_event` on every auth operation. Refused sign-ins and codes are saved on their own (`save_refusal`), with the IP and reason. |
| D | Filling the audit log with failed sign-ins | Bounded by the anonymous rate limits per IP: 10 sign-ins a minute, 3 password codes per 15 minutes. **Residual:** many addresses multiply this, and the limiter allows everything while Redis is down. |
| I | Signing keys at rest | Private keys AES-GCM-encrypted under `JWT_KEK`; only public keys served via JWKS. |
| D | Lockout used to lock victims out | Accepted: lockout is time-boxed (30 min) and applies only at the login endpoint. |
| E | Staff member gives themselves more access | Nobody can change their own roles, widen a role they hold, or give out a permission they lack; only an admin can make an admin. Permissions are read on every request (`app/modules/iam/roles/`, `tests/security/test_staff_permissions.py`). |
| E | One person requests and approves | Self-approval is refused whatever roles they hold; each operation has its own approve permission; a SACCO can require two approvers above an amount. **Residual:** two staff working together, or an admin who creates a second account. |
| E | Revoked session keeps working | Redis JTI check on every decode (IAM contract). |
| — | **Gap:** a compromised signing key cannot be killed instantly | `KeyService.rotate()` moves the old key to `retiring`, and it still verifies tokens for 75 min. See `incident-response-plan.md` §Signing key compromise. |

## ledger

| | Threat | Mitigation |
|---|---|---|
| S | — | Only reachable through module services, behind a staff permission (`needs(...)`). |
| T | Editing or deleting posted journals | Append-only by contract (rule 4); reversals are new entries; manual GL entries need maker-checker (rule 7). Enforced in Postgres: per-tenant triggers reject UPDATE/DELETE/TRUNCATE on `journal_entries`, `journal_lines`, `savings_transactions`, `share_transactions` and `loan_repayments` (`app/modules/ledger/append_only.py`, tenant migration 021). The only bypass is the superuser-only `session_replication_role`, used by test cleanup and never by app code (guard test). The app runs as `sacco_app` (not a superuser, owns nothing, not a member of the owner role, and has no UPDATE/DELETE/TRUNCATE on these tables), so SQL on the app's connection can neither rewrite rows nor disable the triggers (`tests/security/test_db_roles.py`). **Residual:** the `sacco_owner` role (migrations + the `provisioner` worker) and the `sacco` superuser (role setup, backups, archival) can still disable them; their credentials never reach api/worker/beat containers. |
| R | Unattributed postings | Audit log + every posting is tied to its originating operation (`source_module`/`source_id`). |
| I | Cross-tenant GL reads | Schema isolation. |
| D | — | Rate limiting. |
| E | Unbalanced or float money | Balanced double-entry in the same transaction (rule 3); `DECIMAL(19,4)` / minor units only (rule 5). |

## members

| | Threat | Mitigation |
|---|---|---|
| S | Member impersonates another member | `aud="member:<slug>"`, `sub` = member id; member routes never accept a client-supplied member id. |
| T | KYC fields changed without review | `KycReviewService.approve` is the only path that applies KYC fields; it is audited. |
| R | Status changes without trace | Member status changes need maker-checker (rule 7). |
| I | PII exposure (`national_id_number`, `id_document_number`) | Schema isolation, scrubbed from telemetry. **Gap:** stored in plaintext. Whether to add field-level encryption waits on the pentest (launch-readiness item). |
| D | — | Rate limiting. |
| E | Member writes beyond KYC + loan apply | Member write surface is exactly two endpoints (member auth contracts). |

## shares / savings

| | Threat | Mitigation |
|---|---|---|
| S | — | A staff permission (`needs(...)`) or `CurrentMember` on every route. |
| T | Balance tampering | Balances are derived from journal lines, never stored as the source of truth; `system_debit`/`system_credit` are not callable from HTTP routes. |
| R | — | Audit log + `source_module`/`source_id` on transactions. |
| I | Member sees another member's accounts | `/member/savings`, `/member/shares` are filtered to `current_member.id`; cross-member access gets 404 (`tests/security/test_cross_tenant_isolation.py`). |
| D | — | Rate limiting. |
| E | Withdrawal past liens | `get_available_balance()` always subtracts active liens (credit v1b contracts). |

## fees

| | Threat | Mitigation |
|---|---|---|
| S/E | Unauthorised fee waivers | Fee waivers need maker-checker (rule 7). |
| T | Retroactive amount changes | Amount is snapshotted on the assessment (fees contracts). |
| R | — | `FeeAssessmentService.assess()` is the only creation path, and it is audited. |
| I | Cross-member fee reads | `/member/fees` is self-scoped. |
| D | Assessment job runaway | Beat job, partial collection is a normal outcome rather than a retry storm. |

## credit

| | Threat | Mitigation |
|---|---|---|
| S | Member applies as someone else | `member_id` = `submitted_by` = current member (member auth contracts). |
| T | Snapshot balance edits outside services | `scripts/check_snapshot_writes.sh` CI ripgrep; nightly `reconcile_loan_snapshots`. |
| R | Approvals or write-offs without trace | `credit.approve_application` and `credit.write_off` executors; quorum 2 above the threshold. |
| I | Cross-member loan reads | `/member/loans` is self-scoped; 404 on cross-member access. |
| D | — | Rate limiting. |
| E | Bypassing approval | Only the registered executors run approvable operations. |

## reporting

| | Threat | Mitigation |
|---|---|---|
| I | Statement for another member | `/member/statement` has no id parameter; it is always the current member. |
| T | Template injection in PDFs | WeasyPrint with server-side templates; data is autoescaped. |
| D | Expensive report generation | Materialised beat runs; member statements are bounded by date range plus the rate limit. |
| S/R/E | — | Covered by IAM and the audit log. |

## billing (platform_)

| | Threat | Mitigation |
|---|---|---|
| S | Tenant reads another tenant's invoices | `/billing/me/*` checks `tenant_id == current_user.tenant_id`; 404 on mismatch (`test_cross_tenant_isolation.py`, billing cases). |
| T | Payment confirmed by the person who recorded it | `billing.confirm_payment` maker-checker; self-approval rejected. |
| R | — | Executors + audit log; idempotency keys on payments. |
| I | Finance data to support staff | Billing reads need `CurrentFinance`. |
| D | — | Rate limiting. |
| E | Hard cancel without approval | Only the `billing.cancel_subscription` and `tenant.cancel` executors may hard-cancel. |

## exports

| | Threat | Mitigation |
|---|---|---|
| S/I | Downloading another member's export | `/member/exports/*` is self-scoped; 404 on cross-member access (isolation suite covers list, detail, download, cancel). |
| T | Export state tampering | `MemberExportService` is the only writer; only the beats move state. |
| R | Who downloaded what | A `download` audit row on every download. |
| I | Shareable links leaking | No signed or shareable URLs in v1; download is authenticated through Next proxies that keep the bearer token on the server. |
| D | Large exports | Queue beat with `FOR UPDATE SKIP LOCKED`; 30-day retention nulls payloads. |
| E | — | Member router cannot reach operator exports. |

## search

| | Threat | Mitigation |
|---|---|---|
| I | Cross-tenant hits | `GET /search` takes the schema from the session and ANDs `term tenant_schema=<schema>`; `types=` can only narrow within the audience (`resolve_indices`). The isolation suite asserts the term filter is present using a recording ES fake. |
| T | Writing to the index from requests | The reconcile beat is the only ES writer. |
| S/R/D/E | — | IAM + rate limiting; platform search is support+ and platform-entity only. |

## rate_limit

| | Threat | Mitigation |
|---|---|---|
| S | Spoofed `X-Forwarded-For` to dodge limits | Trusted only behind `RATE_LIMIT_TRUSTED_PROXY` (Caddy). |
| D | Abuse floods | Per-identity token buckets (atomic Lua). **Accepted risk:** fail-open on Redis outage, by contract, so availability wins over limiting; the signal is `sacco_rate_limit_redis_health=0`. |
| E | Tenant raises its own limits | Overrides come only from plan features JSONB; the admin surface is read-only. |
| T/R/I | — | Labels carry no PII; 429 body is fixed. |

## offboarding

| | Threat | Mitigation |
|---|---|---|
| T/E | Single operator cancels a tenant | `tenant.cancel` maker-checker, quorum 2, superuser. |
| I | Archived tenant data | Archives are age-encrypted, the recipient key exists only on the host, and the app never handles dumps. |
| D | Writes to a read-only tenant | `_check_offboarding_gate` 403s writes in `read_only` and everything after. |
| R | — | `tenant_lifecycle_events` + outbox notices. |
| S | — | Platform auth. |

## impersonation

| | Threat | Mitigation |
|---|---|---|
| S | Support staff enter a SACCO without its consent | Only that SACCO's admin can approve a request (`/support-access`); no platform role can grant access; the reason must be at least 10 characters. |
| T | A visitor changes the SACCO's records | View-only: every write by a support visitor is refused (403) in the tenant auth dependencies. |
| E | A platform admin takes over a SACCO through its admin account | Needed to restore a locked-out SACCO. A password link goes only to the admin's own email, never to the platform user, and the SACCO's other admins are notified. Residual: a platform admin could add an admin account under an email they control; a SACCO with one admin has nobody else to notice. |
| E | A SACCO admin adds a second person and approves their own request | The password link is emailed only to the new person. Residual: an admin could add an email address they control. Audited, not prevented. |
| R | Impersonated actions look like the tenant's own | `actor_label='<email> (impersonating)'` + `impersonation_id` on tenant audit rows. |
| I | Shadow users visible to operators | Lists filter `impersonation_id IS NULL`; GET/PATCH/password reset on shadows return 404 (isolation suite). |
| E | Long-lived impersonation | `IMPERSONATION_MAX_MINUTES` (30); only the visitor can mint tokens; the visitor, the SACCO's admin or a platform admin can end it; ending kills the shadow's sessions in the same transaction. |
| T/D | — | Terminal states are constraint-enforced. |

---

## Gaps summary (feeds `launch-readiness-review.md`)

1. ~~Ledger append-only is enforced by convention, not by a DB trigger.~~ Closed for the app's connection: DB triggers (tenant migration 021) plus the owner / DML-only runtime role split (`scripts/setup_db_roles.py`, tenant migration 022). Residual: owner- and superuser-held credentials (migrate, provisioner, infra) can still disable the triggers.
2. Member national ID / ID document numbers are stored in plaintext (decision after the pentest).
3. A compromised signing key keeps verifying for up to 75 min after rotation (no immediate-revoke path).
4. Secrets live in `.env` files on the host, with no vault (`secrets-management.md`).
5. CI `pip-audit` / `pnpm audit` jobs are report-only; known findings are untriaged.
6. CSP carve-out `style-src 'unsafe-inline'` on API responses (low risk: the API serves JSON, not HTML).
