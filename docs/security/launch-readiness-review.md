# Launch-readiness security review (go/no-go template)

Copy this checklist into the launch decision record and fill it in. Launch
is **no-go** while any item marked **[blocking]** is open, unless a named
owner records an explicit risk acceptance next to it.

Review date: ______  Reviewers: ______  Decision: GO / NO-GO

## A. External work (Phase 9 out-of-scope items, still open)

- [ ] **[blocking]** External penetration test complete. Engagement
      booked, report received, every critical/high finding fixed or
      formally accepted. Scope should include: tenant/member isolation
      (seed: `tests/security/`), JWT audience handling, impersonation,
      maker-checker bypass, exports download, search isolation.
- [ ] **[blocking]** Tabletop exercise run against
      `incident-response-plan.md`, and the gaps it found are fixed in the
      plan.
- [ ] **[blocking]** Escalation contacts and the regulator-notification
      deadline filled in (`incident-response-plan.md` tables).
- [ ] Secrets-management vendor chosen and provisioned (Vault / AWS / GCP),
      with secrets migrated out of `.env` files (`secrets-management.md`).
      If deferred: record the risk acceptance and confirm the host-hardening
      controls (file mode 600, restricted SSH).
- [ ] Field-level encryption decision for `members.national_id_number` /
      `id_document_number`, made from the pentest findings. Record the
      decision either way.

## B. CI gates

- [x] `security-scan.yml` `python-audit` and `portal-audit` jobs block on any
      finding that is not listed, with a reason, in
      `.github/audit-exceptions.json` (2026-12-29, after upgrading everything
      with a usable fix). Most exceptions belong to Storybook 8, a developer
      tool that is never deployed; zod 4 and the Storybook upgrade remain.
- [ ] `dependency-review` (PRs) confirmed active. It already fails PRs that
      introduce vulnerable dependencies.
- [ ] Lint, mypy and test jobs actually run and pass on the release commit
      (a job that never starts is not a pass).

## C. Hardening gaps from `threat-model.md`

- [x] Ledger append-only enforced at DB level: triggers reject
      UPDATE/DELETE/TRUNCATE on `journal_entries`, `journal_lines`,
      `savings_transactions`, `share_transactions` and `loan_repayments`
      (`app/modules/ledger/append_only.py`, tenant migration 021, commit
      812fd15). **Rollout:** an environment is covered only once its tenants
      are migrated to 021; `scripts/deploy.sh` runs
      `scripts/migrate_all_tenants.py` on every deploy (active and suspended
      tenants).
- [x] Separate DB roles: api/worker/beat run as `sacco_app` (no superuser,
      owns nothing, DML only, and no UPDATE/DELETE/TRUNCATE on the money
      tables); `sacco_owner` owns every schema object and is used only by
      migrations and the `provisioner` worker. `scripts/setup_db_roles.py`
      (run by `deploy.sh` before migrating), platform migration 017, tenant
      migration 022; proven by `tests/security/test_db_roles.py`. Design:
      `docs/superpowers/specs/2026-12-28-db-role-split-design.md`. Infra (the
      backup sidecar, offboarding archival) still connects as the `sacco`
      superuser. **Rollout:** on an existing host, once:
      `git pull --ff-only && scripts/add_db_role_secrets.sh && make deploy`.
- [ ] Signing-key emergency revoke: a committed, tested script for
      emergency rotation, and a decision on whether the 75-min retiring
      window needs an "immediate retire" path.
- [ ] `JWT_KEK` rotation procedure rehearsed on staging.
- [ ] `COOKIE_SECRET` either wired up or removed (it is unused today).

## D. Configuration on the production host

- [ ] `APP_ENV=production` (enables HSTS, disables `/docs`, `/redoc`,
      `/openapi.json`, refuses stub auth modes).
- [ ] `PLATFORM_AUTH_MODE` / `TENANT_AUTH_MODE` / `MEMBER_AUTH_MODE` = `jwt`.
- [ ] `RATE_LIMIT_ENABLED=true`, with `RATE_LIMIT_TRUSTED_PROXY` matching
      the real proxy topology.
- [ ] Security headers present on a live response (`curl -I`):
      `Strict-Transport-Security`, `Content-Security-Policy`,
      `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
      `Permissions-Policy`.
- [ ] Backups verified: a recent `passed` restore drill on
      `/platform/operations/backups`.
- [ ] Logfire alerts applied to the live project (`docs/observability-runbook.md`).
- [ ] Every secret on the host freshly generated for production (no staging
      reuse).

## E. In-app verification

- [ ] `/platform/settings/security`: the latest dependency scan is under
      24 h old, and the vulnerability count has been reviewed.
- [ ] `/platform/security/incidents`: no `open` / `investigating`
      incidents at high or critical severity.
- [ ] `make test-fast T=tests/security/` green on the release commit.

## Sign-off

| Role | Name | Date | GO / NO-GO |
|---|---|---|---|
| Engineering lead | | | |
| Platform superuser / founder | | | |
| Security reviewer (external) | | | |
