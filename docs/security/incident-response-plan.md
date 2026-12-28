# Security incident response plan

Status: 2026-12-27. Written for this team to run. **Not yet validated:** the
tabletop exercise that tests this plan is an open item in
`launch-readiness-review.md`.

**System of record:** the security incident log in the admin portal,
`/platform/security/incidents` (API `/platform/security/incidents`, table
`platform.security_incidents`). Every incident gets a row as soon as it is
suspected. Severity, status and resolution time are kept up to date there,
and every change is audited (`AuditableMixin`). Logging and updating
require a platform **admin**; any platform user (support and up) can read
the log.

## Roles

| Role | Who | Responsibility |
|---|---|---|
| Incident lead | First platform admin to confirm the incident, until handed over | Owns the log entry, makes containment calls, coordinates communication |
| Responder(s) | Engineers with host/DB access | Containment, eradication, recovery |
| Approver(s) | Second platform admin / superuser | Second signature on maker-checker actions (e.g. tenant cancel) |
| Comms | Founder / account owner | Tenant SACCO notification and regulator notification |

Fill in names and phone numbers before launch (launch-readiness item):

| Escalation step | Contact | When |
|---|---|---|
| 1. On-call engineer | _TBD_ | Any alert or report |
| 2. Incident lead (platform admin) | _TBD_ | Confirmed or likely incident, within 30 min |
| 3. Superuser / founder | _TBD_ | Severity high/critical, or any tenant data exposure |
| 4. External (legal / regulator / affected SACCOs) | _TBD_ | Confirmed personal-data breach, within the legal deadline |

## Severity

| Severity | Examples | Response target |
|---|---|---|
| critical | Cross-tenant data exposure; signing key or `JWT_KEK` compromise; ledger tampering | Start immediately, 24/7 |
| high | Single-tenant data exposure; compromised platform account; exploitable dependency CVE on an exposed path | Within 4 h |
| medium | Compromised tenant user account; suspicious activity with no confirmed access | Next business day |
| low | Hardening finding; non-exploitable advisory | Backlog |

## 1. Detection

Sources:
- Logfire alerts (`infra/observability/logfire/alerts/`, runbooks in
  `docs/alert-runbooks/`), especially API error rate, rate-limit block
  rate and single-tenant traffic share.
- Dependency scans: the daily `scan_dependencies` beat (portal:
  `/platform/settings/security`) and the CI `security-scan.yml` artifacts.
- Audit-log review (`/platform/audit`): unexpected approvals,
  impersonations, role changes.
- Reports from tenants, members or the pentester.

First action: **log the incident** (status `open`) with the detection time,
what was observed and the initial severity. Move it to `investigating`
when work starts.

## 2. Containment

Pick the narrowest action that stops the harm. Record each one in the
incident description.

| Situation | Action | Path |
|---|---|---|
| Compromised platform user | Deactivate the user; revoke all their sessions | Platform users page / `SessionService.revoke_all_for_user` |
| Compromised tenant user / member | Deactivate; revoke sessions; reset password | Tenant users admin (`/platform/tenants/{id}/users`) |
| Active impersonation abuse | End it from the SACCO's Support access page, or revoke it (platform admin), which kills the shadow's sessions in the same transaction | `POST /platform/impersonations/{id}/revoke` |
| Tenant must be stopped | Suspend the tenant (maker-checker) | `tenant.suspend` |
| Signing key compromise | Emergency rotate both audiences (`secrets-management.md`, step 4). **Limitation:** the old key still verifies for 75 min, so also revoke the sessions of every account that could have been targeted. If the risk can't wait 75 min, stop the API (maintenance) until the key retires. | `KeyService.rotate` |
| `JWT_KEK` / host / DB dump compromise | Rotate the KEK + signing keys, then every secret in `secrets-management.md` | Manual procedure |
| Abuse traffic | Lower limits through plan overrides, or block at Caddy | Phase 6 / Caddyfile |
| Vulnerable dependency on an exposed path | Pin or upgrade and deploy; disable the feature if there's no fix | Normal deploy |

Preserve evidence before you change anything: export the relevant
`audit_log` rows (platform and tenant schemas) and Logfire traces, and
take a DB snapshot (pgBackRest backup) before any destructive change.

## 3. Eradication

- Remove the root cause (patch, config fix, revoke the credential).
- Confirm no persistence remains: unexpected platform users, signing keys
  the lifecycle can't explain, active impersonations, unusual approval
  requests.
- If isolation was involved, add a regression case to
  `tests/security/test_cross_tenant_isolation.py` (the canonical suite).

## 4. Recovery

- Restore service step by step (reactivate the tenant or users) and watch
  the alerts.
- If data was damaged, follow `docs/runbooks/restore-from-pitr.md` /
  `single-tenant-recovery.md`. Financial data is corrected with **reversal
  entries**, never edits (rule 4).
- Set status `resolved` and enter `resolved_at` on the log entry.

## 5. Lessons learned

Within 5 business days of resolution:
- Write a blameless post-mortem: timeline, root cause, what worked, what
  didn't. Link or summarise it in the incident description.
- Turn follow-ups into tracked work items.
- Update this plan and `threat-model.md` if a new threat or gap appeared.
- Set status `closed`.

## Notification

- Affected SACCO tenants: notify their admins (by email until the real
  email provider ships; the in-app `system_announcement` notification is
  available).
- Personal-data breaches: follow the applicable data-protection law (for
  example Uganda's Data Protection and Privacy Act, 2019, which requires
  notifying the regulator). Legal owns the deadline. Record it in the
  escalation table above before launch.

## Routine rotation

Rotation schedules are in `secrets-management.md` §Schedule. Routine
rotations are **not** incidents and don't go in the incident log.
