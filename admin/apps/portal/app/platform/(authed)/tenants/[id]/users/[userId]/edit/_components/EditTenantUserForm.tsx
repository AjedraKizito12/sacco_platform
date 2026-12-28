"use client";

import { useRouter } from "next/navigation";
import { queryKeys } from "@sacco/api-client";
import type { TenantUserOut, TenantUserPatchInput } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { EditStaffForm } from "@/components/staff/EditStaffForm";

/** The platform can rename or (de)activate a SACCO admin, not change roles. */
export function EditTenantUserForm({
  tenantId,
  user,
}: {
  tenantId: string;
  user: TenantUserOut;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const back = () => router.push(`/platform/tenants/${tenantId}/users/${user.id}`);
  return (
    <EditStaffForm
      user={user}
      withRole={false}
      save={({ full_name, is_active }: TenantUserPatchInput) =>
        resources.tenants.patchUser(tenantId, user.id, {
          ...(full_name !== undefined ? { full_name } : {}),
          ...(is_active !== undefined ? { is_active } : {}),
        }) as Promise<{ data?: unknown; error?: unknown }>
      }
      invalidates={[queryKeys.tenants.users(tenantId)]}
      onSaved={back}
      onCancel={back}
    />
  );
}
