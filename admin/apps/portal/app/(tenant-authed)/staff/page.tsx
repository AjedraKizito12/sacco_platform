import Link from "next/link";
import { Button } from "@sacco/ui";
import type { TenantUserOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { StaffTable } from "@/components/staff/StaffTable";

export const metadata = { title: "Staff" };

export default async function StaffPage() {
  const { resources } = await getTenantPageContext("staff.manage");
  const { data, error } = await (resources.staff.list() as Promise<{
    data?: TenantUserOut[];
    error?: unknown;
  }>);
  if (!data) throw new Error(`Failed to load staff: ${JSON.stringify(error)}`);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h1 className="text-[var(--text-h3)] font-semibold">Staff</h1>
        <div className="flex items-center gap-3">
          <Button asChild variant="secondary">
            <Link href="/staff/roles">Roles</Link>
          </Button>
          <Button asChild>
            <Link href="/staff/new">Add staff member</Link>
          </Button>
        </div>
      </div>
      <StaffTable
        id="staff"
        rows={data}
        basePath="/staff"
        showRole
        emptyState={{
          title: "No staff yet",
          description: "Add the people who work with your members.",
        }}
      />
    </div>
  );
}
