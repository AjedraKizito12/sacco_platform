"use client";

import { useRouter } from "next/navigation";
import { queryKeys } from "@sacco/api-client";
import type { TenantUserOut, TenantUserPatchInput } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import type { PasswordCode } from "@/components/staff/CreateStaffDialog";
import { EditStaffForm } from "@/components/staff/EditStaffForm";
import { PasswordCodeButton } from "@/components/staff/PasswordCodeButton";
import { passwordCodeInstructions } from "@/components/staff/copy";

/** Everything the SACCO admin can change about one staff member. */
export function StaffMemberActions({ user, slug }: { user: TenantUserOut; slug: string }) {
  const router = useRouter();
  const { resources } = useAuth();
  return (
    <div className="flex flex-col gap-4">
      <EditStaffForm
        user={user}
        withRole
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
        <PasswordCodeButton
          issue={() =>
            resources.staff.resetPassword(user.id) as Promise<{
              data?: PasswordCode;
              error?: unknown;
            }>
          }
          instructions={passwordCodeInstructions(slug)}
        />
      </div>
    </div>
  );
}
