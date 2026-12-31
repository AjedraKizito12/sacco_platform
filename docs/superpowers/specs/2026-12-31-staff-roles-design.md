# Staff roles — design

Work plan item 2.6. Until now a SACCO had two kinds of staff: the admin
(`is_admin`) and everyone else. Now each SACCO defines its own roles, a person
may hold several, and every staff action needs a named permission.

## Permissions

- One fixed catalogue in code: `app/modules/iam/permissions.py`. One permission
  per kind of action (view, do or request, approve, manage) in ten areas, with
  the plain name the portal shows. SACCOs choose from it; they cannot invent one.
- A permission can `need` others (taking a deposit needs seeing savings accounts
  and members). The needed ones are added when a role is saved.
- Three are for the admin only and can't go into a role: granting support access,
  setting the two-approver amount, and raising a request by hand (`POST /approvals`).
- Every staff route names its permission with `needs(...)`; several mean "any of
  these". `tests/security/test_sacco_roles.py` holds the whole route map and
  fails when a route is missing from it. A few routes are open to any signed-in
  staff (own notifications, search); search returns only what the person may view.

## Who holds what

- Permissions add up over a person's roles. They are read from the database on
  every request, so a change takes effect on the next click.
- `is_admin` stays the protected marker. It *is* the Admin role: a fixed set in
  code (`ADMIN_PERMISSIONS`), so an admin can never be locked out of staff and
  settings. An admin views, manages and approves everything but does no daily
  entry, unless they also hold a working role.
- Tables (tenant migration 027): `staff_roles`, `staff_role_permissions`,
  `staff_user_roles`, `approval_settings`. Only `RoleService` writes the first three.
- Each SACCO starts with Manager, Loan officer and Cashier. They are ordinary
  roles: rename, change or delete them.

### Existing staff

- Everyone gets all three starting roles, so nobody loses access.
- One gap: today any account manager can approve a manual ledger entry, but the
  agreed duties leave that to the admin. A SACCO that already has account
  managers therefore also gets a "Journal approver" role, held by them. The admin
  can take it away.

## Approvals

- Each operation type names a request and an approve permission where its executor
  is registered. `ApprovalService` checks the approve permission on every approve
  and reject, so the module routes and the general approvals page behave alike. An
  operation type with no permission can't be approved.
- Self-approval stays refused whatever roles someone holds. An approval already
  given stands if the approver later loses the permission.
- `approval_settings.two_approver_amount` (off until set): a request above it
  needs two different approvers.
- The number is fixed when the request is made: the highest of what the caller
  asked for, the product's own rule, and two when above the amount. The amount
  comes from `approval_terms` functions registered beside the executors, so no
  caller, including `POST /approvals`, can ask for less.
- The request row is locked while someone decides, so two approvers acting at the
  same moment are both counted.
- The approvals page shows the operations a person may request or approve, plus
  their own requests. "Waiting for approval" notices go to people who can approve.

### Payouts and small write-offs

- A payout used to be immediate. It is now a request
  (`credit.disburse_loan`): `POST /credit/loans/{application_id}/disburse` answers
  202 with the approval request, and the existing payout service runs on approval,
  with its own guarantor and account checks. One open request per application.
- A write-off at or below the product's threshold used to be immediate for anyone.
  It still is for someone who may approve write-offs; for anyone else it becomes a
  request needing one approval.

## Safeguards

- Changing roles needs `staff.manage_roles`. Someone who isn't an admin can only
  give, take away or put into a role permissions they hold themselves.
- Nobody can change their own roles, or edit a role so that they gain a permission.
- Only an admin can make, change or deactivate an admin. The last active admin
  still can't be removed.
- A role someone holds can't be deleted (409; the database also refuses).
- Support access stays view-only; member sign-ins are untouched.
- Role changes and the two-approver amount are written to the audit log with
  before and after.

## Refusals

`PermissionDenied` answers 403 with `code: "permission_denied"` and a sentence
naming the missing permission. The portal hides what a person can't use and shows
that sentence if the server refuses anyway.
