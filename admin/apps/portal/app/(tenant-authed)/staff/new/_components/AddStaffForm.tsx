"use client";

import { queryKeys } from "@sacco/api-client";
import { useAuth } from "@/auth/use-auth";
import { CreateStaffDialog } from "@/components/staff/CreateStaffDialog";
import type { PasswordEmail } from "@/components/staff/copy";

export function AddStaffForm() {
  const { resources } = useAuth();
  return (
    <CreateStaffDialog
      title="Add staff member"
      description="They get an email with a link to choose their password. Only they see it."
      submitLabel="Add staff member"
      withRole
      create={(vars) =>
        resources.staff.create(vars) as Promise<{ data?: PasswordEmail; error?: unknown }>
      }
      invalidates={[queryKeys.staff.root()]}
      listPath="/staff"
    />
  );
}
