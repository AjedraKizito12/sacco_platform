"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Card, toast } from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import type { StaffRoleOut, TenantUserOut } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { ROLES_HELP } from "@/components/staff/copy";
import { RoleChecklist } from "@/components/staff/RoleChecklist";

/** The roles one person holds. */
export function StaffRolesForm({ user, roles }: { user: TenantUserOut; roles: StaffRoleOut[] }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [chosen, setChosen] = useState((user.roles ?? []).map((r) => r.id));

  const mutation = useTypedMutation<unknown, string[]>(
    async (ids) => {
      const res = await (resources.staff.setRoles(user.id, ids) as Promise<{
        data?: unknown;
        error?: unknown;
      }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates: [queryKeys.staff.root()],
      onSuccess: () => {
        toast.success("Roles saved", { description: "They apply straight away." });
        router.refresh();
      },
      onError: (error) => {
        toast.error("The roles were not saved", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <Card className="flex max-w-xl flex-col gap-4 p-6">
      <div className="flex flex-col gap-1">
        <h2 className="text-[var(--text-h5)] font-semibold">Roles</h2>
        <p id="roles-help" className="text-[13px] text-[var(--text-secondary)]">{ROLES_HELP}</p>
      </div>
      <RoleChecklist roles={roles} value={chosen} onChange={setChosen} describedBy="roles-help" />
      <div>
        <Button disabled={mutation.isPending} onClick={() => mutation.mutate(chosen)}>
          Save roles
        </Button>
      </div>
    </Card>
  );
}
