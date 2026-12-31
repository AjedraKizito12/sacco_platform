"use client";

import { queryKeys } from "@sacco/api-client";
import type { StaffRoleOut } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { CreateStaffDialog } from "@/components/staff/CreateStaffDialog";
import type { PasswordEmail } from "@/components/staff/copy";

export function AddStaffForm({
  canAddAdmin,
  roles,
}: {
  canAddAdmin: boolean;
  /** Left out when this person may not give out roles. */
  roles?: StaffRoleOut[];
}) {
  const { resources } = useAuth();
  return (
    <CreateStaffDialog
      title="Add staff member"
      description="They get an email with a link to choose their password. Only they see it."
      submitLabel="Add staff member"
      withRole={canAddAdmin}
      {...(roles ? { roles } : {})}
      create={(vars) =>
        resources.staff.create(vars) as Promise<{ data?: PasswordEmail; error?: unknown }>
      }
      invalidates={[queryKeys.staff.root()]}
      listPath="/staff"
    />
  );
}
