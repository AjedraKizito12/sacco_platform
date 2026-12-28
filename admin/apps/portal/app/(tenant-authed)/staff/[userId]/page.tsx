import type { ReactNode } from "react";
import { notFound } from "next/navigation";
import { Card, FormattedDate, RelativeTime, StatusBadge } from "@sacco/ui";
import { tenantUserRoleLabel, type TenantUserOut } from "@sacco/schemas";
import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import { StaffMemberActions } from "./_components/StaffMemberActions";

export const metadata = { title: "Staff member" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

export default async function StaffMemberPage({
  params,
}: {
  params: Promise<{ userId: string }>;
}) {
  const { userId } = await params;
  const { user, slug, resources } = await getTenantPageContext();
  requireSaccoAdmin(user);
  const { data } = await (resources.staff.get(userId) as Promise<{
    data?: TenantUserOut;
    error?: unknown;
  }>);
  if (!data) notFound();

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">{data.full_name}</h1>
      <Card className="flex max-w-xl flex-col gap-3 p-6">
        <Row label="Email">{data.email}</Row>
        <Row label="Role">{tenantUserRoleLabel(data.is_admin)}</Row>
        <Row label="Status">
          <StatusBadge entity="tenant_user" status={data.is_active ? "active" : "inactive"} />
        </Row>
        <Row label="Last sign-in">
          {data.last_login_at ? <RelativeTime value={data.last_login_at} /> : "Never"}
        </Row>
        <Row label="Added">
          <FormattedDate value={data.created_at} />
        </Row>
      </Card>
      <StaffMemberActions user={data} slug={slug} />
    </div>
  );
}
