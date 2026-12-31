import { notFound } from "next/navigation";
import { Count } from "@sacco/ui";
import type { StaffPermissionAreaOut, StaffRoleOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { RoleEditor } from "@/components/staff/RoleEditor";

export const metadata = { title: "Role" };

export default async function RolePage({ params }: { params: Promise<{ roleId: string }> }) {
  const { roleId } = await params;
  const { user, resources, can } = await getTenantPageContext("staff.manage");
  const [{ data: role }, { data: areas, error }] = await Promise.all([
    resources.staff.getRole(roleId) as Promise<{ data?: StaffRoleOut; error?: unknown }>,
    resources.staff.listPermissions() as Promise<{
      data?: StaffPermissionAreaOut[];
      error?: unknown;
    }>,
  ]);
  if (!role) notFound();
  if (!areas) throw new Error(`Failed to load permissions: ${JSON.stringify(error)}`);

  const mayGive = user.is_admin ? undefined : (user.permissions ?? []);
  // Someone who isn't an admin may change only roles that hold no more than they do.
  const withinReach = !mayGive || role.permissions.every((p) => mayGive.includes(p));

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-[var(--text-h3)] font-semibold">{role.name}</h1>
        <p className="text-[var(--text-secondary)]">
          <Count value={role.holders} /> {role.holders === 1 ? "person holds" : "people hold"} this
          role.
        </p>
      </div>
      <RoleEditor
        key={role.updated_at}
        role={role}
        areas={areas}
        canEdit={can("staff.manage_roles") && withinReach}
        {...(mayGive ? { mayGive } : {})}
      />
    </div>
  );
}
