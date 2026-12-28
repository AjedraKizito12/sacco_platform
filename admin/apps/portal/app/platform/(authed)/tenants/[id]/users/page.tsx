import Link from "next/link";
import { Button } from "@sacco/ui";
import type { TenantUserOut } from "@sacco/schemas";
import {
  getPlatformPageContext,
  requirePlatformPermission,
} from "@/auth/server-page-context";
import { userHasPermission } from "@/auth/permissions";
import { TenantUsersTable } from "./_components/TenantUsersTable";

export const metadata = { title: "SACCO admins" };

export default async function TenantUsersPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { user, resources } = await getPlatformPageContext();
  requirePlatformPermission(user, "platform.tenants.users.read");

  const { data } = await (
    resources.tenants.listUsers(id) as Promise<{ data?: TenantUserOut[]; error?: unknown }>
  );
  const canWrite = userHasPermission(user, "platform.tenants.users.write");

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h1 className="text-[var(--text-h3)] font-semibold">SACCO admins</h1>
        {canWrite ? (
          <Button asChild>
            <Link href={`/platform/tenants/${id}/users/new`}>Add admin</Link>
          </Button>
        ) : null}
      </div>
      <p className="max-w-2xl text-[var(--text-secondary)]">
        The people who run this SACCO. They add and manage its other staff themselves.
      </p>
      <TenantUsersTable rows={data ?? []} tenantId={id} />
    </div>
  );
}
