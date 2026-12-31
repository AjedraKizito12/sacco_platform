import type { StaffPermissionAreaOut, StaffRoleOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { RoleEditor } from "@/components/staff/RoleEditor";

export const metadata = { title: "Create role" };

export default async function NewRolePage({
  searchParams,
}: {
  searchParams: Promise<{ copy?: string }>;
}) {
  const { copy } = await searchParams;
  const { user, resources } = await getTenantPageContext("staff.manage_roles");
  const [{ data: areas, error }, { data: copyOf }] = await Promise.all([
    resources.staff.listPermissions() as Promise<{
      data?: StaffPermissionAreaOut[];
      error?: unknown;
    }>,
    (copy ? resources.staff.getRole(copy) : Promise.resolve({})) as Promise<{
      data?: StaffRoleOut;
    }>,
  ]);
  if (!areas) throw new Error(`Failed to load permissions: ${JSON.stringify(error)}`);

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">
        {copyOf ? `Copy ${copyOf.name}` : "Create role"}
      </h1>
      <RoleEditor
        areas={areas}
        canEdit
        {...(copyOf ? { copyOf } : {})}
        {...(user.is_admin ? {} : { mayGive: user.permissions ?? [] })}
      />
    </div>
  );
}
