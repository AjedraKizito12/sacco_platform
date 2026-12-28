"use client";

import { queryKeys } from "@sacco/api-client";
import { useAuth } from "@/auth/use-auth";
import { CreateStaffDialog, type PasswordCode } from "@/components/staff/CreateStaffDialog";
import { passwordCodeInstructions } from "@/components/staff/copy";

export function AddStaffForm({ slug }: { slug: string }) {
  const { resources } = useAuth();
  return (
    <CreateStaffDialog
      title="Add staff member"
      description="They can sign in once they have set a password with the code you get next."
      submitLabel="Add staff member"
      withRole
      create={(vars) =>
        resources.staff.create(vars) as Promise<{ data?: PasswordCode; error?: unknown }>
      }
      invalidates={[queryKeys.staff.root()]}
      listPath="/staff"
      codeInstructions={passwordCodeInstructions(slug)}
    />
  );
}
