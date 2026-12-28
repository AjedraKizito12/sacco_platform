"use client";

import { useAuth } from "@/auth/use-auth";
import { PasswordLinkButton } from "@/components/staff/PasswordLinkButton";
import type { PasswordEmail } from "@/components/staff/copy";

export function ResetPasswordButton({
  tenantId,
  userId,
  email,
}: {
  tenantId: string;
  userId: string;
  email: string;
}) {
  const { resources } = useAuth();
  return (
    <PasswordLinkButton
      email={email}
      send={() =>
        resources.tenants.resetUserPassword(tenantId, userId) as Promise<{
          data?: PasswordEmail;
          error?: unknown;
        }>
      }
    />
  );
}
