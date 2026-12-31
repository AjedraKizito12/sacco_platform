"use client";

import { useRouter } from "next/navigation";
import { queryKeys } from "@sacco/api-client";
import type { TenantUserOut, TenantUserPatchInput } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { EditStaffForm } from "@/components/staff/EditStaffForm";
import { PasswordLinkButton } from "@/components/staff/PasswordLinkButton";
import type { PasswordEmail } from "@/components/staff/copy";

/** Name, sign-in and password link of one staff member. */
export function StaffMemberActions({
  user,
  canMakeAdmin,
}: {
  user: TenantUserOut;
  canMakeAdmin: boolean;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  return (
    <div className="flex flex-col gap-4">
      <EditStaffForm
        user={user}
        withRole={canMakeAdmin}
        save={(vars: TenantUserPatchInput) =>
          resources.staff.patch(
            user.id,
            vars as { full_name?: string; is_active?: boolean; is_admin?: boolean },
          ) as Promise<{ data?: unknown; error?: unknown }>
        }
        invalidates={[queryKeys.staff.root()]}
        onSaved={() => router.refresh()}
      />
      <div>
        <PasswordLinkButton
          email={user.email}
          send={() =>
            resources.staff.resetPassword(user.id) as Promise<{
              data?: PasswordEmail;
              error?: unknown;
            }>
          }
        />
      </div>
    </div>
  );
}
