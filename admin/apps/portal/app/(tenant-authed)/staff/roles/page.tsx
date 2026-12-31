import Link from "next/link";
import { Button } from "@sacco/ui";
import type { StaffRoleOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { RolesTable } from "./_components/RolesTable";

export const metadata = { title: "Roles" };

export default async function RolesPage() {
  const { resources, can } = await getTenantPageContext("staff.manage");
  const { data, error } = await (resources.staff.listRoles() as Promise<{
    data?: StaffRoleOut[];
    error?: unknown;
  }>);
  if (!data) throw new Error(`Failed to load roles: ${JSON.stringify(error)}`);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h1 className="text-[var(--text-h3)] font-semibold">Roles</h1>
        <div className="flex items-center gap-3">
          <Button asChild variant="secondary">
            <Link href="/staff">Staff</Link>
          </Button>
          {can("staff.manage_roles") ? (
            <Button asChild>
              <Link href="/staff/roles/new">Create role</Link>
            </Button>
          ) : null}
        </div>
      </div>
      <p className="max-w-2xl text-[var(--text-secondary)]">
        A person can hold several roles, and what they allow adds up. Nobody can approve
        their own request, whatever roles they hold. An admin manages staff, products and
        settings and approves requests; for daily entry they also need a role.
      </p>
      <RolesTable rows={data} />
    </div>
  );
}
