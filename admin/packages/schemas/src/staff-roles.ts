import { z } from "zod";

/**
 * What SACCO staff can be allowed to do. Mirrors CATALOGUE in
 * app/modules/iam/permissions.py; tests/security/test_sacco_roles.py keeps the
 * two equal. Names and grouping come from the API (GET /staff-roles/permissions).
 */
export const STAFF_PERMISSIONS = [
  "members.view",
  "members.register",
  "members.edit",
  "members.identity_request",
  "members.identity_approve",
  "members.review_kyc",
  "members.portal_access",
  "members.status_request",
  "members.status_approve",
  "savings.view",
  "savings.open_account",
  "savings.deposit",
  "savings.withdraw_request",
  "savings.withdraw_approve",
  "savings.manage_products",
  "shares.view",
  "shares.open_account",
  "shares.purchase",
  "shares.redeem_request",
  "shares.redeem_approve",
  "shares.manage_products",
  "loans.view",
  "loans.prepare",
  "loans.approve",
  "loans.payout_request",
  "loans.payout_approve",
  "loans.repay",
  "loans.payroll_request",
  "loans.payroll_approve",
  "loans.write_off_request",
  "loans.write_off_approve",
  "loans.restructure_request",
  "loans.restructure_approve",
  "loans.manage_products",
  "fees.view",
  "fees.charge",
  "fees.collect",
  "fees.waive_request",
  "fees.waive_approve",
  "fees.manage_types",
  "reversals.request",
  "reversals.approve",
  "ledger.view",
  "ledger.journal_request",
  "ledger.journal_approve",
  "ledger.manage_accounts",
  "reports.dashboard",
  "reports.loans",
  "reports.savings",
  "reports.financial",
  "reports.export_member",
  "audit.own_area",
  "audit.view",
  "staff.manage",
  "staff.manage_roles",
  "settings.view",
  "settings.billing",
  "settings.organization",
  "settings.support_access",
  "settings.raise_request",
  "settings.approval_rules",
] as const;
export type StaffPermission = (typeof STAFF_PERMISSIONS)[number];

export interface StaffRoleRef {
  id: string;
  name: string;
}

export interface StaffRoleOut extends StaffRoleRef {
  description: string | null;
  permissions: string[];
  holders: number;
  created_at: string;
  updated_at: string;
}

export interface StaffPermissionOut {
  key: string;
  label: string;
  kind: "view" | "work" | "approve" | "manage";
  /** Added by the API when a role gets this permission. */
  needs: string[];
  /** Can't be put into a role. */
  admin_only: boolean;
  held_by_admin: boolean;
}

export interface StaffPermissionAreaOut {
  key: string;
  label: string;
  permissions: StaffPermissionOut[];
}

export const staffRoleFormSchema = z.object({
  name: z.string().trim().min(1, "Give the role a name").max(60),
  description: z.string().trim().max(300),
  permissions: z.array(z.string()),
});
export type StaffRoleFormInput = z.infer<typeof staffRoleFormSchema>;

export interface StaffRoleInput {
  name: string;
  description: string | null;
  permissions: string[];
}

/** `keys` plus everything they need, as the API will save them. */
export function withNeeded(keys: string[], areas: StaffPermissionAreaOut[]): string[] {
  const needs = new Map(areas.flatMap((a) => a.permissions).map((p) => [p.key, p.needs]));
  const out = new Set<string>();
  const add = (key: string) => {
    if (out.has(key)) return;
    out.add(key);
    needs.get(key)?.forEach(add);
  };
  keys.forEach(add);
  return [...out];
}
