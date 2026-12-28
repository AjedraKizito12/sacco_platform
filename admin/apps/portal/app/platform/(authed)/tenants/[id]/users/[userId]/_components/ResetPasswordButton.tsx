"use client";

import { useAuth } from "@/auth/use-auth";
import type { PasswordCode } from "@/components/staff/CreateStaffDialog";
import { PasswordCodeButton } from "@/components/staff/PasswordCodeButton";
import { passwordCodeInstructions } from "@/components/staff/copy";

export function ResetPasswordButton({
  tenantId,
  userId,
}: {
  tenantId: string;
  userId: string;
}) {
  const { resources } = useAuth();
  return (
    <PasswordCodeButton
      issue={() =>
        resources.tenants.resetUserPassword(tenantId, userId) as Promise<{
          data?: PasswordCode;
          error?: unknown;
        }>
      }
      instructions={passwordCodeInstructions()}
    />
  );
}
