"use client";

import type { TenantUserOut } from "@sacco/schemas";
import { StaffTable } from "@/components/staff/StaffTable";

/** The SACCO's admins. The platform never sees its other staff. */
export function TenantUsersTable({
  rows,
  tenantId,
}: {
  rows: TenantUserOut[];
  tenantId: string;
}) {
  return (
    <StaffTable
      id="tenant-users"
      rows={rows}
      basePath={`/platform/tenants/${tenantId}/users`}
      showRole={false}
      emptyState={{
        title: "No admin yet",
        description: "Add the person who will run this SACCO.",
      }}
    />
  );
}
