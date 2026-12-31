import { z } from "zod";
import type { StaffRoleRef } from "./staff-roles";

// Mirrors app/modules/iam/tenant_users/schemas.py.
export interface TenantUserOut {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_admin: boolean;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
  /** Empty when the platform asks: it sees admins, not a SACCO's roles. */
  roles?: StaffRoleRef[];
}

export const tenantUserCreateSchema = z.object({
  email: z.string().trim().toLowerCase().email("Enter a valid email address"),
  full_name: z.string().trim().min(1, "Full name is required").max(200),
  is_admin: z.boolean().default(false),
  role_ids: z.array(z.string()).optional(),
});
export type TenantUserCreateInput = z.infer<typeof tenantUserCreateSchema>;

export const tenantUserPatchSchema = z.object({
  full_name: z.string().trim().min(1, "Full name is required").max(200).optional(),
  is_active: z.boolean().optional(),
  is_admin: z.boolean().optional(),
});
export type TenantUserPatchInput = z.infer<typeof tenantUserPatchSchema>;

/** Everything a person is, e.g. "Admin, Manager". */
export function staffRolesLabel(user: Pick<TenantUserOut, "is_admin" | "roles">): string {
  const names = [...(user.is_admin ? ["Admin"] : []), ...(user.roles ?? []).map((r) => r.name)];
  return names.length > 0 ? names.join(", ") : "No role";
}
