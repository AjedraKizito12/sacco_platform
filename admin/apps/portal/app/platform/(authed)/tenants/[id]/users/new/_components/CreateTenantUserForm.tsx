"use client";

import { queryKeys } from "@sacco/api-client";
import { useAuth } from "@/auth/use-auth";
import { CreateStaffDialog } from "@/components/staff/CreateStaffDialog";
import type { PasswordEmail } from "@/components/staff/copy";

/** The platform can add a SACCO admin, never ordinary staff. */
export function CreateTenantUserForm({ tenantId }: { tenantId: string }) {
  const { resources } = useAuth();
  return (
    <CreateStaffDialog
      title="Add SACCO admin"
      description="This person runs the SACCO and adds its staff. They get an email with a link to choose their password, and the SACCO's other admins are told."
      submitLabel="Add admin"
      withRole={false}
      create={({ email, full_name }) =>
        resources.tenants.createUser(tenantId, { email, full_name }) as Promise<{
          data?: PasswordEmail;
          error?: unknown;
        }>
      }
      invalidates={[queryKeys.tenants.users(tenantId)]}
      listPath={`/platform/tenants/${tenantId}/users`}
    />
  );
}
