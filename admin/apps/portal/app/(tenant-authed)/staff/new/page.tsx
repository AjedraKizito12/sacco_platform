import type { StaffRoleOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { AddStaffForm } from "./_components/AddStaffForm";

export const metadata = { title: "Add staff member" };

export default async function NewStaffPage() {
  const { user, resources, can } = await getTenantPageContext("staff.manage");
  const { data: roles } = can("staff.manage_roles")
    ? await (resources.staff.listRoles() as Promise<{ data?: StaffRoleOut[]; error?: unknown }>)
    : {};
  return <AddStaffForm canAddAdmin={user.is_admin === true} {...(roles ? { roles } : {})} />;
}
